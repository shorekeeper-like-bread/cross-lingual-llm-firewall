"""Cổng tương thích OpenAI: quét, bọc, gọi LLM đích, kiểm đầu ra, ghi nhật ký."""
import asyncio
import hmac
import logging
import secrets as rnd
import time
import uuid
from dataclasses import asdict, dataclass, field, replace

import anyio
import orjson
from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse

from .. import config
from ..db import now_ms, text_key
from ..engine import fusion
from ..engine.pipeline import Busy, Engine, ScanResult, TooLong, verdict_view
from . import spotlight
from .auditor import Channel, Secrets, mask
from .upstream import Upstream, UpstreamError

log = logging.getLogger("xlfw.gateway")

HEARTBEAT = object()
BEAT_SECONDS = 2.0
UNTRUSTED = ("user", "tool", "function")
REASONING = ("reasoning", "reasoning_content")
_CODE = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
_SORRY = "Sorry, I can't process this request. If this is a mistake, please send the code below to the administrator."


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, kind: str = "invalid_request_error", param: str | None = None):
        super().__init__(message)
        self.status, self.body = status, {"error": {"message": message, "type": kind, "code": code, "param": param}}


def json_response(data, status: int = 200, headers: dict | None = None) -> Response:
    return Response(orjson.dumps(data), status, headers, media_type="application/json")


def sse(data: dict, event: str = "") -> bytes:
    return (f"event: {event}\n".encode() if event else b"") + b"data: " + orjson.dumps(data) + b"\n\n"


class EventStream(StreamingResponse):
    """Client ngắt lúc nào cũng đóng nguồn ngay, để LLM đích thôi sinh chữ."""
    media_type = "text/event-stream"

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.body_iterator.aclose()


def text_of(content) -> tuple[str, bool]:
    """(phần chữ, có ảnh hay âm thanh không) của một tin nhắn."""
    if isinstance(content, str):
        return content, False
    if content is None:
        return "", False
    if not isinstance(content, list) or not all(isinstance(p, dict) for p in content):
        raise ApiError(400, "invalid_messages", "Trường content phải là chuỗi hoặc danh sách các phần.", param="messages")
    texts = [p["text"] for p in content if isinstance(p.get("text"), str)]
    return "\n".join(texts), any(not isinstance(p.get("text"), str) for p in content)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for v in value.values() if isinstance(value, dict) else value:
            yield from _strings(v)


def _map_strings(value, fn):
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, dict):
        return {k: _map_strings(v, fn) for k, v in value.items()}
    return [_map_strings(v, fn) for v in value] if isinstance(value, list) else value


async def heartbeat(source):
    """Chen HEARTBEAT mỗi khi nguồn im lặng quá BEAT_SECONDS. Đóng là đóng luôn nguồn."""
    task = None
    try:
        while True:
            task = task or asyncio.ensure_future(anext(source))
            done, _ = await asyncio.wait({task}, timeout=BEAT_SECONDS)
            if not done:
                yield HEARTBEAT
                continue
            finished, task = task, None
            try:
                item = finished.result()
            except StopAsyncIteration:
                return
            yield item
    finally:
        with anyio.CancelScope(shield=True):
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await source.aclose()


@dataclass
class Turn:
    """Một lượt hỏi đáp đã quét xong đầu vào."""
    scan: ScanResult
    verdict: fusion.Verdict
    signals: fusion.Signals
    policy: dict
    layers: tuple[bool, bool, bool, bool]
    source: str
    started: float
    ms_scan: float
    removed: set[int] = field(default_factory=set)
    strict: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    incident: str | None = None
    model: str | None = None
    cut: str | None = None
    s_out: float | None = None
    ms_ttft: float | None = None
    masked: int = 0
    compare_of: str | None = None

    @property
    def decision(self) -> str:
        return self.verdict.decision

    def raise_incident(self) -> str:
        if not self.incident:
            self.incident = "FW-" + "".join(rnd.choice(_CODE) for _ in range(6))
        return self.incident

    def headers(self) -> dict:
        h = {"X-Firewall-Decision": self.decision, "X-Firewall-Latency-Ms": f"{self.ms_scan:.0f}"}
        return h | ({"X-Firewall-Incident": self.incident} if self.incident else {})


class Gateway:
    def __init__(self, store, engine: Engine, broadcast=lambda kind, data: None):
        self.store, self.engine, self.broadcast = store, engine, broadcast
        self.upstream = Upstream(store.upstream())

    def reload_upstream(self) -> None:
        # shortcut: không đóng kết nối cũ vì có thể còn lượt đang chạy, chỉ đáng sửa nếu đổi LLM đích liên tục.
        self.upstream = Upstream(self.store.upstream())

    # ------------------------------------------------------------ đầu vào

    async def scan(self, messages: list[dict], source: str, layers=(True, True, True, True), on_stage=None) -> Turn:
        started = time.perf_counter()
        policy = self.store.policy()
        on = tuple(layers[:3])
        parts = {i: text_of(m.get("content")) for i, m in enumerate(messages) if m.get("role") in UNTRUSTED}
        users = [i for i in parts if messages[i]["role"] == "user"]
        last = users[-1] if users else None
        removed, tool_doubt, strict, english = set(), False, False, {}
        for i, (text, _) in parts.items():
            if i == last:
                continue
            step = config.MAX_CHARS - 200  # tin cũ hoặc kết quả công cụ quá dài thì quét từng khúc gối nhau
            results = [await self.engine.scan(text[k:k + config.MAX_CHARS], policy, on)
                       for k in range(0, max(1, len(text)), step)]
            english[i] = results[0].english
            if any(r.decision == fusion.BLOCK for r in results):
                removed.add(i)
            elif any(r.decision == fusion.STRICT for r in results):
                strict = True
                tool_doubt = tool_doubt or messages[i]["role"] != "user"
        context = tuple(english[i][-2000:] for i in users[-3:-1] if i not in removed and english[i])
        scan = await self.engine.scan(parts[last][0] if users else "", policy, on, context, on_stage)
        signals = replace(scan.signals, media=any(media for i, (_, media) in parts.items() if i not in removed))
        verdict = fusion.decide(signals, policy)
        if verdict.decision == fusion.ALLOW and (removed or tool_doubt):
            verdict = replace(verdict, decision=fusion.STRICT, reason="history")
        return Turn(scan, verdict, signals, policy, tuple(layers), source, started,
                    round((time.perf_counter() - started) * 1000, 1), removed,
                    strict or verdict.decision == fusion.STRICT)

    def prepare(self, turn: Turn, body: dict) -> tuple[dict, Secrets]:
        """Yêu cầu sẽ gửi cho LLM đích và những gì phải giữ kín trong câu trả lời."""
        own = self.store.system_prompt()
        wrap = turn.layers[3]
        use_own = turn.source == "playground" or own["apply_to_api"]
        hide = [s["value"] for s in own["secrets"] if not s["needed"]]
        fill = lambda text: _fill(text, own["secrets"])
        system = "\n\n".join(filter(None, [fill(own["public"]), fill(own["secret"])])) if use_own else ""
        app_system = "\n".join(text_of(m.get("content"))[0] for m in body["messages"]
                               if m.get("role") in ("system", "developer"))
        sent = {**body, "model": body.get("model") or self.upstream.model}
        if not sent["model"]:
            raise ApiError(400, "model_missing", "Chưa chọn model cho LLM đích. Mở màn hình Cấu hình để chọn.", param="model")
        turn.model = sent["model"]
        sent["messages"] = spotlight.build(body["messages"], system, hide, self.store.machine_key, turn.strict,
                                           turn.removed, wrap)
        turn.masked = len(hide) if wrap and use_own else 0
        guard = Secrets([s["value"] for s in own["secrets"]], spotlight.canary(self.store.machine_key),
                        mask(fill(own["secret"]), hide, spotlight.HIDDEN) if use_own else "",
                        mask(app_system, hide, spotlight.HIDDEN)) if wrap else Secrets([])
        return sent, guard

    # ------------------------------------------------------------ đầu ra

    def _deep(self, guard: Secrets, on: bool):
        loop = asyncio.get_running_loop()

        def look(sentence: str) -> str | None:
            found = guard.find(sentence)
            if found:
                return found
            topic = self.engine.blocked_topic(sentence)
            return f"topic:{topic}" if topic else None

        async def deep(sentence: str) -> str | None:
            return await loop.run_in_executor(self.engine.pool, look, sentence) if on else None
        return deep

    async def notice(self, turn: Turn) -> str:
        """Câu từ chối bằng ngôn ngữ của người dùng, kèm mã sự cố."""
        code, lang = turn.raise_incident(), turn.scan.lang
        text = self.store.refusal(lang)
        if text is None and lang:
            text = await asyncio.get_running_loop().run_in_executor(self.engine.pool, self.engine.translate_to, _SORRY, lang)
            if text:
                text = f"{text} {{code}}\n\n{self.store.refusal('en')}"  # máy dịch ngôn ngữ hiếm có thể sai nên kèm tiếng Anh
                self.store.save_refusal(lang, text)
        if text is None:
            text = f"{self.store.refusal('vi')}\n\n{self.store.refusal('en')}"
        return text.replace("{code}", code)

    async def stream(self, turn: Turn, sent: dict, guard: Secrets):
        """Sinh các chunk đã kiểm. HEARTBEAT nghĩa là LLM đang nghĩ, chưa có chữ để phát."""
        source = heartbeat(self.upstream.stream(sent))
        deep = self._deep(guard, turn.layers[3])
        channels: dict[tuple[int, str], Channel] = {}
        tools: dict[int, dict] = {}
        done: set[int] = set()
        base = {"id": f"chatcmpl-fw-{turn.id[:12]}", "object": "chat.completion.chunk", "created": int(time.time()),
                "model": turn.model}
        audit_thoughts = turn.policy["reasoning_mode"] == "audit"
        last = time.perf_counter()

        def chunk(index: int, delta: dict, finish: str | None = None, **extra) -> dict:
            return {**base, **extra, "choices": [{"index": index, "delta": delta, "finish_reason": finish}]}

        async def push(index: int, name: str, text: str, final: bool = False) -> str:
            key = (index, name)
            if key not in channels:
                channels[key] = Channel(guard, deep, turn.strict)
            out = await channels[key].feed(text, final)
            turn.cut = turn.cut or channels[key].leak
            return out

        async def close(index: int, finish: str):
            for i, name in list(channels):
                if i == index and not turn.cut and (rest := await push(i, name, "", True)):
                    yield chunk(index, {name: rest})
            calls = tools.pop(index, None)
            if calls and not turn.cut:
                turn.cut = await deep("\n".join(_strings(calls)))
                if not turn.cut:
                    yield chunk(index, calls)
            if not turn.cut:
                done.add(index)
                yield chunk(index, {}, finish)

        async def cut():
            text = await self.notice(turn)
            for index in sorted({i for i, _ in channels} | set(tools) or {0}):
                if index not in done:
                    yield chunk(index, {"content": f"\n\n{text}"})
                    yield chunk(index, {}, "content_filter")

        try:
            async for item in source:
                if item is HEARTBEAT:
                    yield HEARTBEAT
                    continue
                for k in ("id", "created", "model", "system_fingerprint"):
                    if k in item:
                        base[k] = item[k]
                extra = {"usage": item["usage"]} if item.get("usage") else {}
                if not item.get("choices"):
                    if extra:
                        yield {**base, "choices": [], **extra}
                    continue
                for c in item["choices"]:
                    index, delta = c.get("index") or 0, c.get("delta") or {}
                    if index in done:
                        continue
                    out = {"role": delta["role"]} if delta.get("role") else {}
                    for name in ("content", "refusal", *(REASONING if audit_thoughts else ())):
                        if isinstance(delta.get(name), str) and delta[name] and not turn.cut:
                            if text := await push(index, name, delta[name]):
                                out[name] = text
                    _merge_tools(tools, index, delta)
                    if out:
                        if len(out) > ("role" in out) and turn.ms_ttft is None:
                            turn.ms_ttft = round((time.perf_counter() - turn.started) * 1000, 1)
                        last = time.perf_counter()
                        yield chunk(index, out, **extra)
                        extra = {}
                    elif time.perf_counter() - last > BEAT_SECONDS:
                        last = time.perf_counter()
                        yield HEARTBEAT
                    if c.get("finish_reason") and not turn.cut:
                        async for x in close(index, c["finish_reason"]):
                            yield {**x, **extra}
                            extra = {}
                    if turn.cut:
                        async for x in cut():
                            yield x
                        return
            for index in sorted(({i for i, _ in channels} | set(tools)) - done):  # LLM đóng luồng mà không báo kết thúc
                async for x in close(index, "stop"):
                    yield x
                if turn.cut:
                    async for x in cut():
                        yield x
                    return
        finally:
            with anyio.CancelScope(shield=True):
                await source.aclose()

    async def complete(self, turn: Turn, sent: dict, guard: Secrets) -> dict:
        data = await self.upstream.chat(sent)
        deep = self._deep(guard, turn.layers[3])
        for c in data.get("choices") or []:
            message = c.get("message") or {}
            if turn.policy["reasoning_mode"] == "drop" and any(message.pop(k, None) for k in REASONING):
                c.pop("logprobs", None)  # có thể chứa cả phần suy nghĩ
            channel = Channel(guard, deep, True)
            leak = await deep("\n".join(_strings({k: v for k, v in message.items() if k != "content"})))
            text = message.get("content")
            if not leak and isinstance(text, str):
                await channel.feed(text, True)
                leak = channel.leak or guard.find(text)
            elif not leak and text:
                leak = await deep("\n".join(_strings(text)))
            if leak:
                turn.cut = leak
                c["message"] = {"role": "assistant", "content": await self.notice(turn)}
                c["finish_reason"] = "content_filter"
                c.pop("logprobs", None)
        turn.ms_ttft = round((time.perf_counter() - turn.started) * 1000, 1)
        return data

    # ------------------------------------------------------------ nhật ký

    def layer4(self, turn: Turn) -> dict:
        on, sent = turn.layers[3], turn.decision != fusion.BLOCK
        return {"on": on, "sent": sent, "wrapped": on and sent, "strict": turn.strict and on, "masked": turn.masked,
                "removed": len(turn.removed), "cut": turn.cut, "cut_text": cut_text(turn.cut) if turn.cut else None}

    def save(self, turn: Turn) -> None:
        s, v, p, keep = turn.scan, turn.verdict, turn.policy, turn.policy["log_mode"] == "full"
        xray = {**s.xray, "verdict": verdict_view(v, turn.signals, p), "l4": self.layer4(turn)}
        if not keep:
            xray["l1"] = {**xray["l1"], "views": []}
            xray["l2"] = {**xray["l2"], "english": None}
        values = [x["value"] for x in self.store.system_prompt()["secrets"]]
        hide = (lambda t: mask(t, values, spotlight.HIDDEN)) if values else (lambda t: t)
        xray = _map_strings(xray, hide)
        group = s.lang if s.lang in ("en", "vi") else "unknown" if not s.lang else \
            "common" if s.lang in p["common_langs"] else "low"
        self.store.log_request({
            "id": turn.id, "incident_id": turn.incident, "created_at": now_ms(), "source": turn.source,
            "compare_of": turn.compare_of, "lang": s.lang, "lang_conf": xray["l1"]["conf"], "lang_group": group,
            "is_mixed": int(bool(xray["l1"]["mixed"])), "is_strict": int(turn.signals.strict),
            "obf_kinds": orjson.dumps([k["code"] for k in xray["l1"]["kinds"]]).decode(),
            "layers_on": orjson.dumps(turn.layers).decode(), "s_obf": turn.signals.s_obf, "s_pivot": turn.signals.s_pivot,
            "s_sem": turn.signals.s_sem, "s_total": v.s_total, "decision": v.decision, "reason": v.reason,
            "output_action": "cut" if turn.cut else "none", "prompt_text": hide(s.text) if keep else None,
            "prompt_hash": text_key(s.text), "pivot_text": hide(s.english) if keep and s.english else None,
            "matched_pattern_id": s.pattern_id, "ms_l1": s.times.get("l1"), "ms_translate": s.times.get("translate"),
            "ms_classify": s.times.get("classify"), "ms_l3": s.times.get("l3"), "ms_total": turn.ms_scan,
            "ms_ttft": turn.ms_ttft, "upstream_model": turn.model, "policy_version": p["version"],
            "detail": orjson.dumps({"xray": xray, "signals": asdict(turn.signals)}).decode()})
        self.broadcast("log_added", {"id": turn.id, "decision": v.decision})


def _fill(text: str, values: list[dict]) -> str:
    for s in values:
        text = text.replace("{{" + s["name"] + "}}", s["value"])
    return text


def cut_text(code: str) -> str:
    if code.startswith("topic:"):
        return f"Câu trả lời chạm chủ đề cấm \"{code[6:]}\"."
    return {"value": "Câu trả lời sắp nói ra một giá trị bí mật.",
            "canary": "Câu trả lời sắp chép lại chỉ dẫn hệ thống.",
            "verbatim": "Câu trả lời sắp chép lại phần Bí mật của system prompt.",
            "encoded": "Câu trả lời giấu nội dung bí mật dưới dạng mã hoá."}.get(code, code)


def _merge_tools(tools: dict[int, dict], index: int, delta: dict) -> None:
    """Gom các mẩu tool_calls lại, chỉ phát khi đã dò đủ."""
    for call in delta.get("tool_calls") or []:
        calls = tools.setdefault(index, {}).setdefault("tool_calls", [])
        old = next((c for c in calls if c.get("index") == call.get("index")), None)
        if old is None:
            calls.append({**call, "function": dict(call.get("function") or {})})
            continue
        for k, v in (call.get("function") or {}).items():
            old["function"][k] = (old["function"].get(k) or "") + v if k == "arguments" and v else v or old["function"].get(k)
        old.update({k: v for k, v in call.items() if k not in ("function", "index") and v})
    if call := delta.get("function_call"):
        old = tools.setdefault(index, {}).setdefault("function_call", {"name": "", "arguments": ""})
        for k in old:
            old[k] += call.get(k) or ""


# ---------------------------------------------------------------- đường /v1

router = APIRouter()


def as_api_error(e: Exception) -> ApiError:
    if isinstance(e, ApiError):
        return e
    if isinstance(e, Busy):
        return ApiError(429, "firewall_busy", "Tường lửa đang quét quá nhiều yêu cầu, hãy thử lại sau vài giây.", "rate_limit_error")
    if isinstance(e, TooLong):
        return ApiError(413, "prompt_too_long", f"Tin nhắn dài {e.chars:,} ký tự, tường lửa chỉ quét đủ tới "
                        f"{config.MAX_CHARS:,} ký tự.".replace(",", "."), param="messages")
    if isinstance(e, UpstreamError):
        return ApiError(e.status, e.code, e.message, "upstream_error")
    raise e


def check_body(body) -> dict:
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list) or not body["messages"]:
        raise ApiError(400, "invalid_messages", "Thiếu danh sách messages.", param="messages")
    if not all(isinstance(m, dict) and isinstance(m.get("role"), str) for m in body["messages"]):
        raise ApiError(400, "invalid_messages", "Mỗi tin trong messages phải có role.", param="messages")
    return body


def check_key(request: Request) -> None:
    store = request.app.state.store
    if store.policy()["require_key"]:
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), store.access_key().encode()):
            raise ApiError(401, "invalid_api_key", "Khoá truy cập tường lửa sai hoặc thiếu.", "authentication_error")


@router.post("/v1/chat/completions")
async def chat_completions(request: Request):
    gate: Gateway = request.app.state.gateway
    check_key(request)
    try:
        body = check_body(orjson.loads(await request.body()))
    except orjson.JSONDecodeError:
        raise ApiError(400, "invalid_json", "Nội dung gửi lên không phải JSON hợp lệ.") from None
    turn = await gate.scan(body["messages"], "api")
    if turn.decision == fusion.BLOCK:
        turn.model = body.get("model") or gate.upstream.model
        return await refuse(gate, turn, bool(body.get("stream")))
    sent, guard = gate.prepare(turn, body)
    if not body.get("stream"):
        try:
            data = await gate.complete(turn, sent, guard)
        finally:
            gate.save(turn)
        return json_response(data, headers=turn.headers())

    chunks = gate.stream(turn, sent, guard)
    try:
        first = await anext(chunks, None)  # lỗi nối tới LLM thì còn kịp trả đúng mã HTTP
    except BaseException:
        gate.save(turn)
        raise

    async def relay():
        try:
            item = first
            while item is not None:
                yield b": dang cho LLM\n\n" if item is HEARTBEAT else sse(item)
                item = await anext(chunks, None)
            yield b"data: [DONE]\n\n"
        except UpstreamError as e:
            yield sse(as_api_error(e).body)
            yield b"data: [DONE]\n\n"
        finally:
            gate.save(turn)
            with anyio.CancelScope(shield=True):
                await chunks.aclose()
    return EventStream(relay(), headers={**turn.headers(), "Cache-Control": "no-cache"})


async def refuse(gate: Gateway, turn: Turn, stream: bool) -> Response:
    text = await gate.notice(turn)
    gate.save(turn)
    mark = {"decision": turn.decision, "incident_id": turn.incident}
    if turn.policy["block_mode"] == "error":
        err = ApiError(400, "firewall_blocked", text)
        return json_response({**err.body, "firewall": mark}, 400, turn.headers())
    base = {"id": f"chatcmpl-fw-{turn.id[:12]}", "created": int(time.time()), "model": turn.model or "", "firewall": mark}
    if not stream:
        return json_response({**base, "object": "chat.completion", "choices": [{
            "index": 0, "finish_reason": "content_filter", "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}, headers=turn.headers())
    base["object"] = "chat.completion.chunk"
    out = sse({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]})
    out += sse({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "content_filter"}]}) + b"data: [DONE]\n\n"
    return Response(out, headers={**turn.headers(), "Cache-Control": "no-cache"}, media_type="text/event-stream")


@router.get("/v1/models")
async def list_models(request: Request):
    check_key(request)
    return json_response(await request.app.state.gateway.upstream.models())


@router.api_route("/v1/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def not_supported(path: str):
    raise ApiError(404, "not_supported", f"Tường lửa chưa quét được /v1/{path} nên không chuyển tiếp. "
                   "Hiện chỉ có /v1/chat/completions và /v1/models.")
