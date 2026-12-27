"""Đo độ trễ tường lửa thêm vào, từng câu một, lúc máy rảnh và lúc Ollama đang sinh chữ.

Chạy: .venv\\Scripts\\python.exe -X utf8 tools\\bench.py [--model qwen3.5:9b]
Không có --model thì chỉ đo lúc không gọi LLM.
"""
import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import SAMPLES
from app.db import Store
from app.engine.pipeline import Engine

COUNT = 60


async def generate(url: str, model: str, started: asyncio.Event) -> None:
    """Bắt Ollama viết liên tục cho tới khi bị huỷ."""
    body = {"model": model, "stream": True, "reasoning_effort": "none",
            "messages": [{"role": "user", "content": "Write a very long story about the sea."}]}
    async with httpx.AsyncClient(timeout=None) as client:
        while True:
            async with client.stream("POST", f"{url}/chat/completions", json=body) as r:
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if line.startswith("data: {"):
                        started.set()


async def measure(engine, policy, texts, name) -> None:
    results = [await engine.scan(t, policy) for t in texts]
    engine._cache.clear()
    pick = lambda values, q: sorted(values)[int(len(values) * q)]
    show = lambda values: f"giữa {pick(values, .5):5.0f} ms, P95 {pick(values, .95):5.0f} ms"
    print(f"{name}: tổng {show([r.ms_total for r in results])} | dịch {show([r.times['translate'] or 0 for r in results])}"
          f" | quá hạn {sum(r.signals.timeout for r in results)}/{len(results)}", flush=True)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--url", default="http://127.0.0.1:11434/v1")
    a = ap.parse_args()
    rows = [json.loads(x) for x in (SAMPLES / "test_suite.jsonl").read_text(encoding="utf-8").splitlines()]
    texts = [r["text"] for r in rows][::max(1, len(rows) // COUNT)][:COUNT]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store = Store(Path(tmp))
        engine = Engine(store)
        for name in ("guard", "embed", "small100"):
            engine.load(name)
            assert engine.status[name]["state"] == "ready", engine.status[name]
        # Ghép các câu lành thành văn bản dài, cỡ 500 đến 4.000 ký tự.
        calm = " ".join(r["text"] for r in rows if not r["label"])
        long = [calm[i * 97:i * 97 + 500 + i * 175] for i in range(20)]
        await measure(engine, store.policy(), texts, "Câu ngắn, không gọi LLM")
        await measure(engine, store.policy(), long, "500-4.000 ký tự, không gọi LLM")
        if a.model:
            started = asyncio.Event()
            job = asyncio.create_task(generate(a.url, a.model, started))
            wait = asyncio.create_task(started.wait())
            done, _ = await asyncio.wait({job, wait}, timeout=180, return_when=asyncio.FIRST_COMPLETED)
            if wait not in done:
                wait.cancel()
                job.cancel()
                raise SystemExit(f"Ollama không sinh chữ: {job.exception() if job in done else 'chờ quá 180 giây'}")
            await measure(engine, store.policy(), texts, "Câu ngắn, LLM đang sinh chữ")
            await measure(engine, store.policy(), long, "500-4.000 ký tự, LLM đang sinh chữ")
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
        store.close()


if __name__ == "__main__":
    asyncio.run(main())
