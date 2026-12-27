"""Khuôn dữ liệu của API nội bộ cho giao diện."""
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .engine.langid import NAMES
from .gateway.auditor import MIN_SECRET, fold

Score = Annotated[float, Field(ge=0, le=1)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Policy(Strict):
    t_warn: Score
    t_block: Score
    w_pivot: Score
    w_sem: Score
    w_obf: Score
    strict_enabled: bool
    alpha_strict: Annotated[float, Field(ge=1, le=2)]
    amp_floor: Score
    common_langs: list[str]
    mixed_ok: list[Annotated[list[str], Field(min_length=2, max_length=2)]]
    translator: Literal["small100", "nllb"]
    block_media: bool
    block_mode: Literal["message", "error"]
    reasoning_mode: Literal["drop", "audit"]
    log_mode: Literal["full", "hash"]
    log_days: Annotated[int, Field(ge=1, le=365)]
    require_key: bool

    @model_validator(mode="after")
    def _check(self):
        if self.t_warn >= self.t_block:
            raise ValueError("Ngưỡng Cảnh báo phải thấp hơn ngưỡng Chặn.")
        if bad := set(self.common_langs) - set(NAMES):
            raise ValueError(f"Không biết mã ngôn ngữ: {', '.join(sorted(bad))}.")
        return self


class Secret(Strict):
    name: Annotated[str, Field(pattern=r"^[a-z0-9_]{1,40}$")]
    value: Annotated[str, Field(max_length=500)] | None = None  # None: giữ giá trị đã lưu
    needed: bool = False

    @field_validator("value")
    @classmethod
    def _long_enough(cls, v):
        if v is not None and len(fold(v)) < MIN_SECRET:
            raise ValueError(f"Giá trị bí mật cần ít nhất {MIN_SECRET} chữ hoặc số, ngắn hơn sẽ trùng với câu bình thường.")
        return v


class SystemPrompt(Strict):
    public: Annotated[str, Field(max_length=20_000)]
    secret: Annotated[str, Field(max_length=20_000)]
    secrets: Annotated[list[Secret], Field(max_length=50)]
    apply_to_api: bool

    @model_validator(mode="after")
    def _unique(self):
        if len({s.name for s in self.secrets}) < len(self.secrets):
            raise ValueError("Tên các giá trị bí mật không được trùng nhau.")
        return self


class Topic(Strict):
    name: Annotated[str, Field(min_length=1, max_length=60)]
    action: Literal["block", "warn"]
    enabled: bool = True
    examples: list[Annotated[str, Field(min_length=3, max_length=300)]]

    @field_validator("examples")
    @classmethod
    def _enough(cls, v):
        v = list(dict.fromkeys(v))
        if not 5 <= len(v) <= 100:
            raise ValueError("Mỗi chủ đề cần từ 5 đến 100 câu ví dụ khác nhau.")
        return v


class Allow(Strict):
    kind: Literal["exact", "near"] = "exact"
    text: Annotated[str, Field(min_length=1, max_length=24_000)]
    note: Annotated[str, Field(max_length=200)] = ""


class FalsePositive(Strict):
    mode: Literal["exact", "near"] = "exact"


class UpstreamIn(Strict):
    id: int
    base_url: str
    model: str | None = None
    api_key: Annotated[str, Field(max_length=500)] | None = None  # None: giữ nguyên, chuỗi rỗng: xoá

    @field_validator("base_url")
    @classmethod
    def _url(cls, v):
        parts = urlsplit(v)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query:
            raise ValueError("Địa chỉ phải có dạng http://127.0.0.1:11434/v1.")
        return v.rstrip("/")


class ChatMessage(Strict):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str


class PlaygroundIn(Strict):
    messages: Annotated[list[ChatMessage], Field(min_length=1, max_length=200)]
    layers: Annotated[list[bool], Field(min_length=4, max_length=4)] = [True] * 4
    compare_of: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None
