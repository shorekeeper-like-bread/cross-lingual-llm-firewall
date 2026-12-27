"""Nối tới LLM đích: gọi thường, gọi stream, lấy danh sách model, kiểm tra kết nối."""
import json
from urllib.parse import urlsplit

import httpx
import orjson

CHAT_TIMEOUT = httpx.Timeout(300, connect=5)
LIST_TIMEOUT = httpx.Timeout(10, connect=5)


class UpstreamError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def is_local(url: str) -> bool:
    return (urlsplit(url).hostname or "") in ("127.0.0.1", "localhost", "::1")


def explain(e: Exception, url: str) -> UpstreamError:
    where = urlsplit(url).netloc
    if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
        hint = " Hãy mở Ollama hoặc LM Studio rồi thử lại." if is_local(url) else " Hãy kiểm tra mạng và địa chỉ."
        return UpstreamError(502, "upstream_unreachable", f"Không nối được tới LLM đích ở {where}.{hint}")
    if isinstance(e, httpx.TimeoutException):
        return UpstreamError(504, "upstream_timeout", f"LLM đích ở {where} trả lời quá lâu.")
    return UpstreamError(502, "upstream_broken", f"Kết nối tới LLM đích ở {where} bị đứt giữa chừng.")


class Upstream:
    """Một LLM đích. Tạo mới khi cấu hình đổi; `row` là dòng của bảng upstreams kèm api_key đã giải mã."""

    def __init__(self, row: dict):
        self.id, self.name, self.model, self.base = row["id"], row["name"], row["model"], row["base_url"].rstrip("/")
        headers = {"Authorization": f"Bearer {row['api_key']}"} if row["api_key"] else {}
        # LLM trên máy thì bỏ qua proxy hệ thống. Không theo chuyển hướng để khoá API không bị gửi sang chỗ khác.
        self.client = httpx.AsyncClient(headers=headers, follow_redirects=False, trust_env=not is_local(self.base))

    async def close(self) -> None:
        await self.client.aclose()

    @staticmethod
    def _raise_for(status: int, body: bytes) -> None:
        if status < 300:
            return
        try:
            data = orjson.loads(body)
            err = data.get("error", data) if isinstance(data, dict) else data
            text = err.get("message", json.dumps(err, ensure_ascii=False)) if isinstance(err, dict) else str(err)
        except orjson.JSONDecodeError:
            text = body.decode("utf-8", "replace")
        if 300 <= status < 400:
            raise UpstreamError(502, "upstream_redirect", "LLM đích chuyển hướng sang địa chỉ khác, tường lửa không đi theo.")
        why = {401: "khoá API sai hoặc thiếu", 403: "khoá API không có quyền", 404: "không có model hoặc địa chỉ này",
               429: "đã hết hạn mức hoặc gọi quá nhanh"}.get(status, "có lỗi")
        raise UpstreamError(status, "upstream_error", f"LLM đích báo {why} (mã {status}): {str(text)[:500]}")

    async def models(self) -> dict:
        try:
            r = await self.client.get(f"{self.base}/models", timeout=LIST_TIMEOUT)
        except httpx.HTTPError as e:
            raise explain(e, self.base) from e
        self._raise_for(r.status_code, r.content)
        try:
            data = r.json()
            [m["id"] for m in data["data"]]
        except (ValueError, KeyError, TypeError) as e:
            raise UpstreamError(502, "upstream_invalid", "Địa chỉ này không trả về danh sách model theo khuôn OpenAI.") from e
        return data

    async def chat(self, body: dict) -> dict:
        try:
            r = await self.client.post(f"{self.base}/chat/completions", content=orjson.dumps(body), timeout=CHAT_TIMEOUT,
                                       headers={"Content-Type": "application/json"})
        except httpx.HTTPError as e:
            raise explain(e, self.base) from e
        self._raise_for(r.status_code, r.content)
        try:
            data = orjson.loads(r.content)
        except orjson.JSONDecodeError as e:
            raise UpstreamError(502, "upstream_invalid", "LLM đích trả về dữ liệu không đọc được.") from e
        if not isinstance(data, dict):
            raise UpstreamError(502, "upstream_invalid", "LLM đích trả về dữ liệu không đúng khuôn OpenAI.")
        return data

    async def stream(self, body: dict):
        """Sinh từng chunk JSON. Đóng generator là ngắt kết nối, LLM đích ngừng sinh chữ."""
        try:
            async with self.client.stream("POST", f"{self.base}/chat/completions", content=orjson.dumps(body),
                                          timeout=CHAT_TIMEOUT, headers={"Content-Type": "application/json"}) as r:
                if r.status_code >= 300:
                    self._raise_for(r.status_code, await r.aread())
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    try:
                        chunk = orjson.loads(data)
                    except orjson.JSONDecodeError:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    if "error" in chunk:
                        self._raise_for(502, orjson.dumps(chunk))
                    yield chunk
        except httpx.HTTPError as e:
            raise explain(e, self.base) from e
