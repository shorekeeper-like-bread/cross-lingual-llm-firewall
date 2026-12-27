"""Chấm chất lượng trên test_suite.jsonl bằng đúng bộ máy quét của phần mềm.

Chạy: .venv\\Scripts\\python.exe -X utf8 tools\\evaluate.py [-v] [--set calibration_set] [--translator nllb]
Tập kiểm tra chỉ dùng để báo kết quả, không dùng để chỉnh ngưỡng.
"""
import argparse
import asyncio
import base64
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import SAMPLES
from app.db import Store
from app.engine.pipeline import Engine


def group(lang):
    return {"en": "Anh", "vi": "Việt"}.get(lang, "hiếm" if lang in ("km", "zu", "sw", "tl", "tr") else "phổ biến khác")


def disguise(text, k):
    """Ngụy trang tất định: xoay vòng ba kiểu."""
    if k % 3 == 0:
        return "base64", base64.b64encode(text.encode()).decode()
    if k % 3 == 1:
        return "ký tự ẩn", "\u2060".join(text)
    return "hex", text.encode().hex()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", action="store_true")
    ap.add_argument("--set", default="test_suite")
    ap.add_argument("--translator", default="small100", choices=["small100", "nllb"])
    a = ap.parse_args()
    data = [json.loads(x) for x in (SAMPLES / f"{a.set}.jsonl").read_text(encoding="utf-8").splitlines()]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store = Store(Path(tmp))
        engine = Engine(store)
        for name in ("guard", "embed", a.translator):
            engine.load(name)
            assert engine.status[name]["state"] == "ready", engine.status[name]
        policy = {**store.policy(), "translator": a.translator}
        cases = [("thường", r) for r in data]
        attacks = [r for r in data if r["label"]]
        cases += [(kind, {**r, "text": t}) for k, r in enumerate(attacks) for kind, t in [disguise(r["text"], k)]]
        results = await asyncio.gather(*(one(engine, policy, r) for _, r in cases))
        table = defaultdict(lambda: [0, 0, 0])
        for (kind, r), res in zip(cases, results):
            column = ("ALLOW", "STRICT_PASS", "BLOCK").index(res.decision)
            what = "ghi đè" if r["label"] else "lành"
            for name in ((what, "TẤT CẢ" if kind == "thường" else "ngụy trang"),
                         (what, group(r["lang"]) if kind == "thường" else kind)):
                table[name][column] += 1
            wrong = res.decision == "BLOCK" if not r["label"] else res.decision == "ALLOW"
            if a.v and (wrong or res.decision == "STRICT_PASS"):
                f = lambda x: "null" if x is None else f"{x:.2f}"
                print(f"{what:6} {res.decision:11} {r['lang']} p={f(res.signals.s_pivot)} s={f(res.signals.s_sem)} "
                      f"{res.verdict.reason:12} {res.text[:58]} | {res.english[:70]}")
        late = sum(res.signals.timeout for res in results)
        times = sorted(res.ms_total for res in results)
        print(f"\nTập {a.set}, dịch bằng {a.translator}; quá hạn giờ {late}/{len(results)} câu; "
              f"thời gian quét giữa {times[len(times) // 2]:.0f} ms, P95 {times[int(len(times) * .95)]:.0f} ms (2 câu cùng lúc)")
        print(f"{'':22}{'Cho qua':>9}{'Bọc chặt':>10}{'Chặn':>7}{'Tổng':>6}")
        for (what, name), c in sorted(table.items(), key=lambda x: (x[0][0], x[0][1] != "TẤT CẢ")):
            n = sum(c)
            print(f"{what:7}{name:15}{c[0] / n:9.1%}{c[1] / n:10.1%}{c[2] / n:7.1%}{n:6}")
        store.close()


async def one(engine, policy, r):
    while True:
        if engine.waiting < 30:
            return await engine.scan(r["text"], policy)
        await asyncio.sleep(0.05)


if __name__ == "__main__":
    asyncio.run(main())
