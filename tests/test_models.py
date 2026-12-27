"""Tải model khi mạng chập chờn: một máy chủ giả ngắt giữa chừng, rồi tải tiếp từ chỗ dở."""
import hashlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import models_mgr

DATA = bytes(range(256)) * 4096


@pytest.fixture
def hub(tmp_path, monkeypatch):
    ranges, plan = [], []           # plan: số byte gửi rồi ngắt, cho từng lần gọi

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asked = self.headers.get("Range")
            ranges.append(asked)
            start = int(asked[6:-1]) if asked else 0
            body = DATA[start:]
            self.send_response(206 if asked else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[:plan.pop(0)] if plan else body)

        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(models_mgr, "ENDPOINT", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(models_mgr, "MODELS", tmp_path)
    file = {"path": "sub/model.bin", "size": len(DATA), "sha256": hashlib.sha256(DATA).hexdigest()}
    monkeypatch.setattr(models_mgr, "MANIFEST", {"thu": {"repo": "a/b", "revision": "r", "files": [file]}})
    yield file, ranges, plan, tmp_path / "thu" / "model.bin"
    server.shutdown()


def fetch():
    done = []
    d = models_mgr.Downloader(on_done=done.append)
    assert d.start("thu") and not d.start("thu")
    end = time.time() + 30
    while d.active("thu") and time.time() < end:
        time.sleep(0.02)
    time.sleep(0.05)
    return d.state["thu"], done


def test_resumes_after_cut(hub):
    _, ranges, plan, final = hub
    plan += [300_000, 200_000]
    state, done = fetch()
    assert state["status"] == "downloaded" and done == ["thu"]
    assert final.read_bytes() == DATA and models_mgr.is_downloaded("thu")
    assert ranges == [None, "bytes=300000-", "bytes=500000-"]


def test_wrong_hash_is_thrown_away(hub):
    file, _, _, final = hub
    file["sha256"] = "0" * 64
    state, done = fetch()
    assert state["status"] == "error" and "sai mã kiểm tra" in state["error"] and not done
    assert not final.exists() and not models_mgr.is_downloaded("thu")


def test_no_network_keeps_what_it_has(hub, monkeypatch):
    _, _, plan, final = hub
    monkeypatch.setattr(models_mgr, "MAX_RETRIES", 0)
    plan.append(300_000)
    state, _ = fetch()
    assert state["status"] == "error" and "Hugging Face" in state["error"]
    assert final.with_name("model.bin.part").stat().st_size == 300_000
    assert fetch()[0]["status"] == "downloaded" and final.read_bytes() == DATA
