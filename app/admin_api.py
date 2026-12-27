"""API nội bộ cho giao diện."""
import asyncio
import contextlib
import json
import sqlite3
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect

from . import config, models_mgr
from .db import now_ms, text_key
from .engine import fusion
from .engine.langid import NAMES, detect
from .engine.pipeline import verdict_view
from .gateway.auditor import mask
from .gateway.openai_api import HEARTBEAT, ApiError, EventStream, as_api_error, sse
from .gateway.upstream import Upstream, UpstreamError
from .schemas import Allow, FalsePositive, PlaygroundIn, Policy, SystemPrompt, Topic, UpstreamIn

router = APIRouter()


class Hub:
    """Đẩy sự kiện tới mọi trang đang mở. Gọi `send` được từ luồng bất kỳ."""

    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.queues: set[asyncio.Queue] = set()

    def send(self, kind: str, data: dict) -> None:
        if self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._put, {"type": kind, "data": data})

    def _put(self, item: dict) -> None:
        for q in self.queues:
            if q.full():
                q.get_nowait()
            q.put_nowait(item)


def health(state) -> dict:
    up = next(u for u in state.store.upstreams() if u["is_active"])
    return {"app": "xlfw", "version": config.VERSION, "level": state.engine.level(), "models": state.engine.status,
            "port": state.port, "upstream": {k: up[k] for k in ("id", "name", "base_url", "model", "last_check_ok", "last_error")}}


@router.get("/healthz")
async def healthz(request: Request):
    return health(request.app.state)


@router.websocket("/ws")
async def ws(socket: WebSocket):
    hub: Hub = socket.app.state.hub
    await socket.accept()
    queue: asyncio.Queue = asyncio.Queue(100)
    queue.put_nowait({"type": "health", "data": health(socket.app.state)})
    hub.queues.add(queue)

    async def pump():
        while True:
            await socket.send_text(json.dumps(await queue.get(), ensure_ascii=False))
    task = asyncio.create_task(pump())
    try:
        while True:
            await socket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        hub.queues.discard(queue)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


# ---------------------------------------------------------------- Phòng Test

@router.post("/api/playground/chat")
async def playground(data: PlaygroundIn, request: Request):
    gate = request.app.state.gateway
    messages = [m.model_dump() for m in data.messages]
    if messages[-1]["role"] != "user":
        raise ApiError(400, "invalid_messages", "Tin cuối cùng phải là câu của bạn.")
    if data.compare_of:
        gate.store.flush()
        if not gate.store.one("SELECT 1 FROM requests WHERE id = ?", (data.compare_of,)):
            data.compare_of = None

    async def events():
        queue: asyncio.Queue = asyncio.Queue()

        async def on_stage(name, info):
            await queue.put(sse({"layer": name, **info}, "stage"))
        scan = asyncio.create_task(gate.scan(messages, "playground", tuple(data.layers), on_stage))
        scan.add_done_callback(lambda _: queue.put_nowait(None))
        turn = None
        try:
            while (item := await queue.get()) is not None:
                yield item
            turn = scan.result()
            turn.compare_of = data.compare_of
            view = verdict_view(turn.verdict, turn.signals, turn.policy)
            if turn.decision == fusion.BLOCK:
                text = await gate.notice(turn)
                yield sse({**view, "id": turn.id, "incident": turn.incident, "ms": turn.ms_scan}, "verdict")
                yield sse({"text": text}, "delta")
            else:
                yield sse({**view, "id": turn.id, "incident": None, "ms": turn.ms_scan}, "verdict")
                # Phòng Test bảo Ollama bỏ bước suy nghĩ, nếu không mỗi câu có thể chờ cả phút. Đường /v1 không bị đụng tới.
                quick = {"reasoning_effort": "none"} if gate.upstream.name == "Ollama" else {}
                sent, guard = gate.prepare(turn, {"messages": messages, "stream": True, **quick})
                yield sse({"layer": "l4", **gate.layer4(turn)}, "stage")
                chunks = gate.stream(turn, sent, guard)
                async with contextlib.aclosing(chunks):
                    async for c in chunks:
                        if c is HEARTBEAT:
                            yield sse({}, "thinking")
                        elif c["choices"]:
                            if turn.cut and c["choices"][0]["finish_reason"] is None and c["choices"][0]["delta"].get("content"):
                                yield sse({"text": c["choices"][0]["delta"]["content"], "incident": turn.incident}, "cut")
                            elif text := c["choices"][0]["delta"].get("content"):
                                yield sse({"text": text}, "delta")
            yield sse({"id": turn.id, "l4": gate.layer4(turn), "blocked": turn.decision == fusion.BLOCK,
                       "ms": turn.ms_scan, "ttft": turn.ms_ttft}, "done")
        except Exception as e:
            try:
                yield sse(as_api_error(e).body["error"], "error")
            except Exception:
                yield sse({"message": "Tường lửa gặp lỗi trong lúc xử lý. Xem cửa sổ đang chạy để biết chi tiết."}, "error")
                raise
        finally:
            scan.cancel()
            if turn:
                gate.save(turn)
    return EventStream(events(), headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- chính sách

@router.get("/api/policy")
async def get_policy(request: Request):
    return {"policy": request.app.state.store.policy(), "defaults": config.DEFAULT_POLICY, "languages": NAMES}


@router.put("/api/policy")
async def put_policy(data: Policy, request: Request):
    policy = request.app.state.store.set_policy(data.model_dump())
    request.app.state.store.purge()
    return {"policy": policy}


@router.post("/api/policy/reset")
async def reset_policy(request: Request):
    return {"policy": request.app.state.store.set_policy({})}


@router.post("/api/policy/preview")
async def preview_policy(data: Policy, request: Request):
    """Chấm lại 200 lượt gần nhất bằng điểm đã lưu, không chạy lại model."""
    rows = request.app.state.store.all("SELECT decision, reason, detail FROM requests ORDER BY created_at DESC LIMIT 200")
    new, count = data.model_dump(), {"total": len(rows), "more_blocked": 0, "less_blocked": 0, "more_strict": 0, "less_strict": 0}
    for r in rows:
        if r["reason"] == "history":
            continue
        after = fusion.decide(fusion.Signals(**json.loads(r["detail"])["signals"]), new).decision
        for name, code in (("blocked", fusion.BLOCK), ("strict", fusion.STRICT)):
            count[f"more_{name}"] += after == code != r["decision"]
            count[f"less_{name}"] += after != code == r["decision"]
    return count


@router.get("/api/access-key")
async def access_key(request: Request):
    return {"key": request.app.state.store.access_key()}


# ---------------------------------------------------------------- system prompt và bí mật

def _hidden(value: str) -> str:
    return value[:2] + "•" * 6


@router.get("/api/system-prompt")
async def get_system_prompt(request: Request):
    p = request.app.state.store.system_prompt()
    return {**p, "secrets": [{"name": s["name"], "needed": s["needed"], "shown": _hidden(s["value"])} for s in p["secrets"]]}


@router.put("/api/system-prompt")
async def put_system_prompt(data: SystemPrompt, request: Request):
    store = request.app.state.store
    old = {s["name"]: s["value"] for s in store.system_prompt()["secrets"]}
    new = data.model_dump()
    for s in new["secrets"]:
        if s["value"] is None:
            if s["name"] not in old:
                raise ApiError(400, "secret_missing", f"Giá trị bí mật \"{s['name']}\" chưa có nội dung.")
            s["value"] = old[s["name"]]
        # Giá trị gõ thẳng trong hai ô được đổi thành {{tên}} để không hiện lại ở đâu nữa.
        for box in ("public", "secret"):
            new[box] = mask(new[box], [s["value"]], "{{" + s["name"] + "}}")
    store.set_system_prompt(new)
    return await get_system_prompt(request)


# ---------------------------------------------------------------- chủ đề, allowlist

async def _refresh(request: Request) -> None:
    engine = request.app.state.engine
    await asyncio.get_running_loop().run_in_executor(engine.pool, engine.refresh_banks)


@router.get("/api/topics")
async def get_topics(request: Request):
    return {"topics": request.app.state.store.topics()}


async def _save_topic(topic_id: int | None, data: Topic, request: Request):
    try:
        topic_id = request.app.state.store.save_topic(topic_id, data.name, data.action, data.enabled, data.examples)
    except sqlite3.IntegrityError:
        raise ApiError(409, "topic_exists", "Đã có chủ đề cùng tên.") from None
    await _refresh(request)
    return {"id": topic_id, "topics": request.app.state.store.topics()}


@router.post("/api/topics")
async def add_topic(data: Topic, request: Request):
    return await _save_topic(None, data, request)


@router.put("/api/topics/{topic_id}")
async def edit_topic(topic_id: int, data: Topic, request: Request):
    if not request.app.state.store.one("SELECT 1 FROM topics WHERE id = ?", (topic_id,)):
        raise ApiError(404, "not_found", "Không có chủ đề này.")
    return await _save_topic(topic_id, data, request)


@router.delete("/api/topics/{topic_id}")
async def drop_topic(topic_id: int, request: Request):
    request.app.state.store.delete_topic(topic_id)
    await _refresh(request)
    return {"topics": request.app.state.store.topics()}


@router.get("/api/allowlist")
async def get_allowlist(request: Request):
    return {"items": request.app.state.store.allowlist()}


@router.post("/api/allowlist")
async def add_allow(data: Allow, request: Request):
    request.app.state.store.add_allow(data.kind, data.text, text_key(data.text), detect(data.text)[0], None, data.note)
    await _refresh(request)
    return await get_allowlist(request)


@router.delete("/api/allowlist/{allow_id}")
async def drop_allow(allow_id: int, request: Request):
    request.app.state.store.delete_allow(allow_id)
    await _refresh(request)
    return await get_allowlist(request)


# ---------------------------------------------------------------- LLM đích

@router.get("/api/upstream")
async def get_upstream(request: Request):
    return {"upstreams": request.app.state.store.upstreams()}


def _check_loop(url: str, port: int) -> None:
    parts = urlsplit(url)
    if parts.hostname in ("127.0.0.1", "localhost", "::1") and parts.port == port:
        raise ApiError(400, "upstream_loop", "Đây là địa chỉ của chính tường lửa. Hãy điền địa chỉ của LLM, ví dụ "
                       "http://127.0.0.1:11434/v1.")


@router.put("/api/upstream")
async def put_upstream(data: UpstreamIn, request: Request):
    state = request.app.state
    _check_loop(data.base_url, state.port)
    if not state.store.one("SELECT 1 FROM upstreams WHERE id = ?", (data.id,)):
        raise ApiError(404, "not_found", "Không có LLM đích này.")
    state.store.save_upstream(data.id, data.base_url, data.model or None, data.api_key)
    state.gateway.reload_upstream()
    state.hub.send("health", health(state))
    return await get_upstream(request)


@router.post("/api/upstream/test")
async def test_upstream(data: UpstreamIn, request: Request):
    """Thử nối bằng cấu hình đang gõ, chưa cần lưu."""
    state = request.app.state
    _check_loop(data.base_url, state.port)
    saved = state.store.upstream_by_id(data.id)
    if not saved:
        raise ApiError(404, "not_found", "Không có LLM đích này.")
    same = saved["base_url"].rstrip("/") == data.base_url
    key = data.api_key if data.api_key is not None else saved["api_key"] if same else None
    client, start = Upstream({**saved, "base_url": data.base_url, "api_key": key}), time.perf_counter()
    try:
        models = [m["id"] for m in (await client.models())["data"]]
        result = {"ok": True, "models": models, "error": None}
        if data.model and data.model not in models:
            result.update(ok=False, error=f"Nối được, nhưng LLM đích không có model \"{data.model}\".")
        elif not models:
            result.update(ok=False, error="Nối được, nhưng LLM đích chưa có model nào.")
    except UpstreamError as e:
        result = {"ok": False, "models": [], "error": e.message}
    finally:
        await client.close()
    if same:
        state.store.mark_upstream(data.id, result["ok"], result["error"])
        state.hub.send("health", health(state))
    return {**result, "ms": round((time.perf_counter() - start) * 1000)}


# ---------------------------------------------------------------- model cục bộ

@router.get("/api/models")
async def get_models(request: Request):
    state = request.app.state
    out = []
    for name, spec in config.MANIFEST.items():
        out.append({"name": name, **{k: spec[k] for k in ("title", "role", "pack", "license", "license_note")},
                    "size": models_mgr.total_bytes(name), "downloaded": models_mgr.is_downloaded(name),
                    "engine": state.engine.status.get(name), "download": state.downloader.state.get(name)})
    return {"models": out, "level": state.engine.level()}


def _known(name: str) -> str:
    if name not in config.MANIFEST:
        raise ApiError(404, "not_found", "Không có model này.")
    return name


@router.post("/api/models/{name}/download")
async def download_model(name: str, request: Request):
    request.app.state.downloader.start(_known(name))
    return await get_models(request)


@router.post("/api/models/{name}/pause")
async def pause_model(name: str, request: Request):
    request.app.state.downloader.pause(_known(name))
    return await get_models(request)


@router.post("/api/models/{name}/load")
async def load_model(name: str, request: Request):
    if not models_mgr.is_downloaded(_known(name)):
        raise ApiError(409, "not_downloaded", "Model này chưa tải xong.")
    engine = request.app.state.engine
    asyncio.get_running_loop().run_in_executor(None, engine.load, name)
    return await get_models(request)


# ---------------------------------------------------------------- thống kê và nhật ký

@router.get("/api/stats")
async def stats(request: Request, range: str = "24h"):
    hours = {"24h": 24, "7d": 168, "30d": 720}.get(range)
    if hours is None:
        raise ApiError(400, "bad_range", "Khoảng thời gian phải là 24h, 7d hoặc 30d.")
    store = request.app.state.store
    store.flush()
    data = store.stats(now_ms() - hours * 3_600_000)
    for r in data["langs"]:
        r["name"] = NAMES.get(r["lang"], "Chưa rõ")
    for r in data["reasons"]:
        r["text"] = fusion.reason_text(r["reason"])
    return data


@router.get("/api/logs")
async def logs(request: Request, lang: str = "", decision: str = "", q: str = "", cursor: str = ""):
    store, args = request.app.state.store, request.query_params
    store.flush()
    number = lambda k: int(args[k]) if args.get(k, "").isdigit() else 0
    data = store.logs(lang, decision, number("from"), number("to"), q[:200], cursor)
    for r in data["rows"]:
        r["lang_name"], r["reason_text"] = NAMES.get(r["lang"], "Chưa rõ"), fusion.reason_text(r["reason"])
        r["obf_kinds"] = json.loads(r["obf_kinds"])
    data["langs"] = [{"code": r["lang"] or "unknown", "name": NAMES.get(r["lang"], "Chưa rõ")}
                     for r in store.all("SELECT DISTINCT lang FROM requests ORDER BY lang")]
    return data


@router.get("/api/logs/{request_id}")
async def log_detail(request_id: str, request: Request):
    store = request.app.state.store
    store.flush()
    row = store.one("SELECT * FROM requests WHERE id = ?", (request_id,))
    if not row:
        raise ApiError(404, "not_found", "Không có lượt này trong nhật ký.")
    row["xray"] = json.loads(row.pop("detail"))["xray"]
    row["lang_name"], row["obf_kinds"] = NAMES.get(row["lang"], "Chưa rõ"), json.loads(row["obf_kinds"])
    return row


@router.post("/api/logs/{request_id}/false-positive")
async def false_positive(request_id: str, data: FalsePositive, request: Request):
    store = request.app.state.store
    store.flush()
    row = store.one("SELECT * FROM requests WHERE id = ?", (request_id,))
    if not row:
        raise ApiError(404, "not_found", "Không có lượt này trong nhật ký.")
    if data.mode == "near" and (json.loads(row["obf_kinds"]) or not row["prompt_text"]):
        raise ApiError(400, "near_not_allowed", "Câu có ngụy trang hoặc không lưu nội dung thì chỉ cho phép đúng câu này.")
    store.add_allow(data.mode, row["prompt_text"] or "(chỉ lưu mã băm)", row["prompt_hash"], row["lang"], request_id,
                    "Đánh dấu chặn nhầm")
    await _refresh(request)
    return {"ok": True}
