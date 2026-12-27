"""Khởi động tường lửa: python -X utf8 -m app.main [--port 8000] [--no-browser]"""
import argparse
import asyncio
import logging
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from contextlib import asynccontextmanager

import orjson
import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import admin_api, config
from .db import Store
from .engine.pipeline import Busy, Engine, TooLong
from .gateway import openai_api
from .gateway.openai_api import ApiError, Gateway, as_api_error, json_response
from .gateway.upstream import UpstreamError
from .models_mgr import Downloader

log = logging.getLogger("xlfw")
HEADERS = [
    (b"content-security-policy", b"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                 b"connect-src 'self' ws://127.0.0.1:* ws://localhost:*; frame-ancestors 'none'; base-uri 'none'"),
    (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")]


class _BodyTooBig(Exception):
    pass


class Shield:
    """Chặn Host lạ (DNS rebinding), Origin lạ (trang web khác gọi vào) và thân yêu cầu quá lớn."""

    def __init__(self, app, state):
        self.app, self.state = app, state

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {k: v.decode("latin-1") for k, v in scope["headers"]}
        hosts = {f"127.0.0.1:{self.state.port}", f"localhost:{self.state.port}"}
        origin = headers.get(b"origin")
        if headers.get(b"host", "").lower() not in hosts:
            return await self._deny(scope, receive, send, 403, "forbidden_host", "Địa chỉ gọi vào không hợp lệ.")
        if origin is not None and origin.lower() not in {f"http://{h}" for h in hosts}:
            return await self._deny(scope, receive, send, 403, "forbidden_origin", "Trang web khác không được gọi vào tường lửa.")
        if scope["type"] == "websocket":
            return await self.app(scope, receive, send)

        size, started = 0, False

        async def limited():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > config.MAX_BODY:
                raise _BodyTooBig
            return message

        async def guarded(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                fresh = [(b"cache-control", b"no-cache")] if scope["path"].startswith(("/css/", "/js/")) else []
                message["headers"] = [*message.get("headers", []), *HEADERS, *fresh]
            await send(message)
        try:
            await self.app(scope, limited, guarded)
        except _BodyTooBig:
            if not started:
                await self._deny(scope, receive, send, 413, "body_too_large", "Yêu cầu lớn hơn 20 MB.")

    @staticmethod
    async def _deny(scope, receive, send, status, code, message):
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        await json_response(ApiError(status, code, message, "firewall_error").body, status)(scope, receive, send)


def create_app(port: int = config.DEFAULT_PORT) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = app.state
        s.hub.loop = asyncio.get_running_loop()
        s.store = Store(config.DATA)
        s.engine = Engine(s.store, lambda: s.hub.send("health", admin_api.health(s)))
        s.gateway = Gateway(s.store, s.engine, s.hub.send)
        s.downloader = Downloader(lambda name, st: s.hub.send("model_progress", {"name": name, **st}), s.engine.load)
        s.engine.load_all()

        async def housekeeping():
            while True:
                s.store.purge()
                await asyncio.sleep(6 * 3600)
        task = asyncio.create_task(housekeeping())
        yield
        task.cancel()
        s.engine.pool.shutdown(wait=False, cancel_futures=True)
        s.store.close()

    app = FastAPI(title="Tường lửa AI đa ngôn ngữ", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.port, app.state.hub = port, admin_api.Hub()
    app.add_middleware(Shield, state=app.state)

    async def api_error(_: Request, e: Exception):
        err = as_api_error(e)
        return json_response(err.body, err.status)
    for kind in (ApiError, Busy, TooLong, UpstreamError):
        app.add_exception_handler(kind, api_error)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, e: RequestValidationError):
        first = e.errors()[0]
        message = first["msg"].removeprefix("Value error, ") if first["type"] == "value_error" else \
            f"Giá trị không hợp lệ ở mục {'.'.join(str(x) for x in first['loc'][1:])}."
        return json_response(ApiError(422, "invalid_value", message).body, 422)

    @app.exception_handler(Exception)
    async def crash(_: Request, e: Exception):
        return json_response(ApiError(500, "firewall_error", "Tường lửa gặp lỗi trong lúc xử lý. Xem cửa sổ đang chạy để "
                                      "biết chi tiết.", "firewall_error").body, 500)

    app.include_router(admin_api.router)
    app.include_router(openai_api.router)

    @app.get("/")
    async def index():
        return FileResponse(config.WEB / "index.html", headers={"Cache-Control": "no-cache"})
    app.mount("/css", StaticFiles(directory=config.WEB / "css"))
    app.mount("/js", StaticFiles(directory=config.WEB / "js"))
    return app


def ours(port: int) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/healthz", timeout=2) as r:
            return orjson.loads(r.read()).get("app") == "xlfw"
    except (OSError, ValueError, AttributeError):
        return False


def grab(port: int) -> socket.socket | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((config.HOST, port))
        return sock
    except OSError:
        sock.close()
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=config.DEFAULT_PORT)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    show = (lambda url: None) if a.no_browser else webbrowser.open
    for port in range(a.port, a.port + 11):
        if sock := grab(port):
            break
        if ours(port):
            print(f"Tường lửa đang chạy sẵn ở http://127.0.0.1:{port}, mình mở lại trang cho bạn.")
            show(f"http://127.0.0.1:{port}/")
            return 0
        print(f"Cổng {port} đang do phần mềm khác dùng, thử cổng kế tiếp.")
    else:
        print(f"Các cổng từ {a.port} đến {a.port + 10} đều bận. Hãy tắt bớt phần mềm rồi chạy lại.")
        return 1

    def open_when_ready():
        for _ in range(120):
            if ours(port):
                print(f"\nTường lửa đã chạy: http://127.0.0.1:{port}\nĐịa chỉ cho ứng dụng của bạn: "
                      f"http://127.0.0.1:{port}/v1\nĐóng cửa sổ này hoặc bấm Ctrl+C để tắt.\n", flush=True)
                return show(f"http://127.0.0.1:{port}/")
            time.sleep(0.5)
    threading.Thread(target=open_when_ready, daemon=True).start()
    server = uvicorn.Server(uvicorn.Config(create_app(port), log_level="warning", timeout_graceful_shutdown=3))
    server.run(sockets=[sock])
    return 0


if __name__ == "__main__":
    sys.exit(main())
