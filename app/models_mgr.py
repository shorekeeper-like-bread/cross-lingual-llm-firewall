"""Tải model từ Hugging Face: tải tiếp khi đứt, tự nối lại, kiểm SHA-256.

Chạy tay: python -X utf8 -m app.models_mgr light      (hoặc small100, nllb, all)
"""
import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from .config import MANIFEST, MODELS

STALL_SECONDS = 20
MAX_RETRIES = 5
ENDPOINT = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")


class Paused(Exception):
    pass


def gpu_memory_mb() -> int:
    """Dung lượng card NVIDIA lớn nhất, 0 nếu không có."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        return max((int(x) for x in out.stdout.split() if x.isdigit()), default=0)
    except (OSError, subprocess.TimeoutExpired):
        return 0


def model_dir(name: str) -> Path:
    return MODELS / name


def file_path(name: str, repo_path: str) -> Path:
    return model_dir(name) / Path(repo_path).name


def is_downloaded(name: str) -> bool:
    # File chỉ mang tên thật sau khi đã khớp SHA-256, nên ở đây chỉ cần so dung lượng.
    return all(
        (p := file_path(name, f["path"])).is_file() and p.stat().st_size == f["size"]
        for f in MANIFEST[name]["files"]
    )


def total_bytes(name: str) -> int:
    return sum(f["size"] for f in MANIFEST[name]["files"])


class Downloader:
    """Mỗi model một luồng tải. `notify(name, state)` được gọi tối đa 4 lần mỗi giây."""

    def __init__(self, notify=lambda name, state: None, on_done=lambda name: None):
        self.notify, self.on_done = notify, on_done
        self.state: dict[str, dict] = {}
        self._stop: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def start(self, name: str) -> bool:
        with self._lock:
            if self.active(name):
                return False
            stop = self._stop[name] = threading.Event()
            self.state[name] = {"status": "downloading", "done": 0, "total": total_bytes(name),
                                "speed": 0.0, "eta": None, "attempt": 0, "error": None}
        threading.Thread(target=self._run, args=(name, stop), name=f"tai-{name}", daemon=True).start()
        return True

    def pause(self, name: str) -> None:
        if name in self._stop:
            self._stop[name].set()

    def active(self, name: str) -> bool:
        return self.state.get(name, {}).get("status") in ("downloading", "verifying")

    def _set(self, name: str, **changes) -> None:
        self.state[name].update(changes)
        self.notify(name, dict(self.state[name]))

    def _run(self, name: str, stop: threading.Event) -> None:
        try:
            self._download(name, stop)
        except Paused:
            self._set(name, status="paused", speed=0.0, eta=None)
        except Exception as e:  # lỗi nào cũng phải hiện lên giao diện, không để luồng chết im
            self._set(name, status="error", speed=0.0, eta=None, error=explain(e))
        else:
            self._set(name, status="downloaded", speed=0.0, eta=0)
            self.on_done(name)

    def _download(self, name: str, stop: threading.Event) -> None:
        spec = MANIFEST[name]
        folder = model_dir(name)
        folder.mkdir(parents=True, exist_ok=True)
        have = 0
        for f in spec["files"]:
            final = file_path(name, f["path"])
            part = final.with_name(final.name + ".part")
            have += next((p.stat().st_size for p in (final, part) if p.exists()), 0)
        need = max(0, total_bytes(name) - have)
        free = shutil.disk_usage(folder).free
        if free < need + 200 * 1024 * 1024:
            raise OSError(f"Ổ đĩa còn {free / 1e9:.1f} GB, cần thêm {need / 1e9:.1f} GB và một ít chỗ trống.")

        meter = Meter(lambda **kw: self._set(name, **kw), total_bytes(name))
        base = 0
        timeout = httpx.Timeout(STALL_SECONDS)
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            for f in spec["files"]:
                final = file_path(name, f["path"])
                if not (final.is_file() and final.stat().st_size == f["size"]):
                    url = f"{ENDPOINT}/{spec['repo']}/resolve/{spec['revision']}/{f['path']}"
                    self._fetch_with_retry(name, client, url, final, f, base, meter, stop)
                base += f["size"]
                meter.update(base, force=True)

    def _fetch_with_retry(self, name, client, url, final, f, base, meter, stop) -> None:
        part = final.with_name(final.name + ".part")
        attempt = 0
        while True:
            before = part.stat().st_size if part.exists() else 0
            try:
                self._fetch(client, url, part, f["size"], base, meter, stop)
                break
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code < 500 and e.response.status_code != 429:
                    raise
                after = part.stat().st_size if part.exists() else 0
                attempt = 1 if after > before else attempt + 1  # còn nhận thêm byte thì đếm lại từ đầu
                if attempt > MAX_RETRIES:
                    raise
                self._set(name, attempt=attempt, speed=0.0, eta=None)
                if stop.wait(2 ** (attempt - 1)):
                    raise Paused from None
        self._set(name, status="verifying", attempt=0)
        if sha256(part) != f["sha256"]:
            part.unlink()
            raise ValueError(f"File {final.name} tải về bị sai mã kiểm tra, đã xoá. Hãy bấm tải lại.")
        part.replace(final)
        self._set(name, status="downloading")

    @staticmethod
    def _fetch(client, url, part, size, base, meter, stop) -> None:
        pos = part.stat().st_size if part.exists() else 0
        if pos > size:
            part.unlink()
            pos = 0
        if pos == size:
            return
        headers = {"Accept-Encoding": "identity"}
        if pos:
            headers["Range"] = f"bytes={pos}-"
        with client.stream("GET", url, headers=headers) as r:
            r.raise_for_status()
            if pos and r.status_code != 206:  # máy chủ không hỗ trợ tải tiếp
                pos = 0
            with open(part, "ab" if pos else "wb") as out:
                for chunk in r.iter_raw():
                    if stop.is_set():
                        raise Paused
                    out.write(chunk)
                    pos += len(chunk)
                    meter.update(base + pos)
        if pos != size:
            raise httpx.ReadError(f"Nhận {pos} trên {size} byte")


class Meter:
    """Tính tốc độ trên cửa sổ 3 giây gần nhất và giới hạn số lần báo."""

    def __init__(self, report, total: int):
        self.report, self.total = report, total
        self.points: list[tuple[float, int]] = []
        self.last = 0.0

    def update(self, done: int, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self.last < 0.25:
            return
        self.last = now
        self.points = [p for p in self.points if now - p[0] < 3.0 and p[1] <= done] + [(now, done)]
        t0, d0 = self.points[0]
        speed = (done - d0) / (now - t0) if now - t0 > 0.2 else 0.0
        self.report(done=done, speed=speed, attempt=0,
                    eta=round((self.total - done) / speed) if speed > 0 else None)


def sha256(path: Path) -> str:
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def explain(e: Exception) -> str:
    if isinstance(e, httpx.TimeoutException):
        return f"Mạng đứng quá {STALL_SECONDS} giây, đã thử lại {MAX_RETRIES} lần. Bấm tải để tiếp tục từ chỗ dở."
    if isinstance(e, httpx.HTTPStatusError):
        return f"Hugging Face trả lỗi {e.response.status_code}. Thử lại sau ít phút."
    if isinstance(e, httpx.TransportError):
        return "Không kết nối được tới Hugging Face. Kiểm tra mạng rồi bấm tải để tiếp tục từ chỗ dở."
    return str(e)


def main(argv: list[str]) -> int:
    """Tải trong cửa sổ dòng lệnh, có thanh tiến trình. setup.bat dùng hàm này."""
    want = argv or ["light"]
    if want == ["all"]:
        want = [n for n, m in MANIFEST.items() if m["pack"] != "fallback"]
    names = [n for w in want for n in ([n for n, m in MANIFEST.items() if m["pack"] == w] or [w])]
    unknown = [n for n in names if n not in MANIFEST]
    if unknown:
        print(f"Không có model tên {', '.join(unknown)}. Các tên hợp lệ: {', '.join(MANIFEST)}, light, all.")
        return 2

    def show(name, s):
        mb = 1024 * 1024
        bar = int(30 * s["done"] / s["total"])
        tail = f"thử lại lần {s['attempt']}/{MAX_RETRIES}" if s["attempt"] else f"{s['speed'] / mb:5.1f} MB/giây"
        if s["status"] == "verifying":
            tail = "đang kiểm tra file"
        print(f"\r  [{'#' * bar}{'.' * (30 - bar)}] {s['done'] / mb:6.1f}/{s['total'] / mb:.1f} MB  {tail}      ", end="", flush=True)

    for name in names:
        print(f"{MANIFEST[name]['title']}: {total_bytes(name) / 1048576:.1f} MB")
        if is_downloaded(name):
            print("  Đã có sẵn.")
            continue
        d = Downloader(notify=show)
        d.start(name)
        try:
            while d.active(name):
                time.sleep(0.2)
        except KeyboardInterrupt:
            d.pause(name)
            print("\n  Đã tạm dừng. Chạy lại lệnh này để tải tiếp.")
            return 1
        print()
        if d.state[name]["status"] != "downloaded":
            print(f"  Lỗi: {d.state[name]['error']}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
