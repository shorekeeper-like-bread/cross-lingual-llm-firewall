"""Chạy tường lửa thật (model thật) trên cổng tạm, phía sau là một LLM giả điều khiển được."""
import asyncio
import json
import os
import tempfile
import threading
import time
from types import SimpleNamespace

_TMP = tempfile.TemporaryDirectory(prefix="xlfw-test-", ignore_cleanup_errors=True)
os.environ["XLFW_DATA"] = _TMP.name

import httpx
import pytest
import uvicorn

from app import config
from app import main as fw


def pytest_collection_modifyitems(items):
    # Chỉ bỏ qua khi chưa tải model nào. Thiếu một phần hay nạp lỗi thì test phải trượt.
    if not any(config.MODELS.glob("*/*")):
        for item in items:
            if "needs_models" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="chưa tải model"))


class FakeLLM:
    """`reply` là danh sách delta sẽ phát; `seen` là các yêu cầu đã nhận."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.reply, self.seen, self.die_after, self.delay, self.closed, self.status = [{"content": "Chào bạn."}], [], None, 0, 0, 200

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return
        body = b""
        while True:
            m = await receive()
            body += m.get("body", b"")
            if not m.get("more_body"):
                break

        async def answer(status, data):
            await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": json.dumps(data).encode()})
        if scope["path"].endswith("/models"):
            return await answer(200, {"object": "list", "data": [{"id": "gia", "object": "model"}]})
        req = json.loads(body)
        self.seen.append(req)
        if self.status != 200:
            return await answer(self.status, {"error": {"message": "model 'x' not found"}})
        base = {"id": "c1", "created": 1, "model": req["model"]}
        if not req.get("stream"):
            text = "".join(d.get("content", "") for d in self.reply)
            extra = {k: v for d in self.reply for k, v in d.items() if k != "content"}
            return await answer(200, {**base, "object": "chat.completion", "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text, **extra}}]})
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
        gone = asyncio.create_task(receive())

        async def chunk(delta, finish=None):
            data = {**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            await send({"type": "http.response.body", "body": b"data: " + json.dumps(data).encode() + b"\n\n", "more_body": True})
        for i, d in enumerate(self.reply):
            if i == self.die_after:
                raise RuntimeError("LLM giả tắt giữa chừng")
            await chunk(d)
            if self.delay:
                await asyncio.sleep(self.delay)
            if gone.done():
                self.closed += 1
                return
        gone.cancel()
        await chunk({}, "stop")
        await send({"type": "http.response.body", "body": b"data: [DONE]\n\n"})


def serve(app, sock):
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical", timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive()
        time.sleep(0.02)
    return server, thread


@pytest.fixture(scope="session")
def _running():
    def free():
        sock = fw.grab(0)
        return sock, sock.getsockname()[1]
    llm = FakeLLM()
    s1, p1 = free()
    s2, p2 = free()
    a = serve(llm, s1)
    app = fw.create_app(p2)
    b = serve(app, s2)
    deadline = time.time() + 60
    while app.state.engine.level() == "loading":
        assert time.time() < deadline
        time.sleep(0.1)
    url = f"http://127.0.0.1:{p2}"
    with httpx.Client(base_url=url, timeout=30, trust_env=False) as http:
        assert http.put("/api/upstream", json={"id": 1, "base_url": f"http://127.0.0.1:{p1}/v1", "model": "gia"}).status_code == 200
        yield SimpleNamespace(http=http, llm=llm, app=app, url=url, port=p2, llm_port=p1, store=app.state.store)
    for server, thread in (b, a):
        server.should_exit = True
        thread.join(5)


@pytest.fixture
def fw_env(_running):
    _running.llm.reset()
    yield _running
    _running.http.post("/api/policy/reset")
