"""Lớp 4, đầu ra: bộ dò lộ bí mật chạy tăng dần trên luồng chữ.

Cam kết: dù LLM cắt chữ ở đâu, không giá trị bí mật nào và không chuỗi NEED từ liên tiếp nào của phần Bí mật
tới được client. Cách làm: chỉ phát tới trước chỗ có thể là điểm bắt đầu của một đoạn trùng.
"""
import base64
import re
import unicodedata
from functools import lru_cache

from ..engine.textnorm import NO_SPACE, normalize, script_of

NEED = 8.0          # số từ liên tiếp trùng với ô Bí mật thì coi là lộ
NEED_APP = 20.0     # với system do ứng dụng tự gửi, chưa biết phần nào là bí mật
MIN_SECRET = 4      # giá trị ngắn hơn (sau khi bỏ dấu, khoảng trắng) thì trùng ngẫu nhiên quá nhiều
_SENTENCE = re.compile(r"[.!?。！？।؟៕។\n]")
_MAX_SENTENCE = 400


@lru_cache(maxsize=8192)
def _fold(ch: str) -> str:
    """Dạng so sánh của một ký tự: bỏ dấu, hoa thường, kiểu chữ; chữ số của mọi hệ chữ về 0-9. Chuỗi rỗng nếu không phải chữ hay số."""
    flat = unicodedata.normalize("NFKD", ch).casefold().replace("đ", "d")
    return "".join(str(unicodedata.decimal(c, c)) for c in unicodedata.normalize("NFKD", flat) if c.isalnum())


def _in_word(ch: str) -> bool:
    """Ký tự ghép thành từ. Chữ số luôn ghép, kể cả chữ số của hệ chữ viết liền như Khmer, Thái."""
    return ch.isdecimal() or script_of(ch) not in NO_SPACE


def fold(text: str) -> str:
    return "".join(map(_fold, text))


def find_spans(text: str, values: list[str]) -> list[tuple[int, int]]:
    flat, at = [], []
    for i, ch in enumerate(text):
        for c in _fold(ch):
            flat.append(c)
            at.append(i)
    joined, spans = "".join(flat), []
    for v in values:
        needle = fold(v)
        start = joined.find(needle) if needle else -1
        while start >= 0:
            spans.append((at[start], at[start + len(needle) - 1] + 1))
            start = joined.find(needle, start + 1)
    return sorted(spans)


def mask(text: str, values: list[str], put: str) -> str:
    """Thay mọi lần xuất hiện của các giá trị, kể cả khi bị chèn dấu cách hay gạch nối."""
    out, pos = [], 0
    for a, b in find_spans(text, values):
        if a >= pos:
            out += [text[pos:a], put]
        pos = max(pos, b)
    return "".join(out) + text[pos:]


def variants(value: str) -> set[str]:
    """Các dạng phải canh của một giá trị: xuôi, ngược, hex và Base64 ở cả ba cách căn byte."""
    raw = value.encode("utf-8")
    out = {fold(value), fold(value)[::-1], raw.hex()}
    for lead in range(3):
        coded = base64.b64encode(b"\0" * lead + raw).decode()
        body = coded[-(-8 * lead // 6):8 * (lead + len(raw)) // 6]
        if len(body) >= 8:
            out.add(fold(body))
    return {v for v in out if len(v) >= MIN_SECRET}


class _Kmp:
    """Theo dõi đoạn đuôi dài nhất đang trùng phần đầu của một mẫu."""

    def __init__(self, pattern: str):
        self.p, self.n = pattern, 0
        self.fail = [0] * len(pattern)
        k = 0
        for i in range(1, len(pattern)):
            while k and pattern[i] != pattern[k]:
                k = self.fail[k - 1]
            k += pattern[i] == pattern[k]
            self.fail[i] = k

    def push(self, c: str) -> bool:
        while self.n and (self.n == len(self.p) or c != self.p[self.n]):
            self.n = self.fail[self.n - 1]
        self.n += c == self.p[self.n]
        return self.n == len(self.p)


def _tokens(text: str):
    """(từ, trọng số): chữ viết liền không khoảng trắng thì mỗi ký tự tính một phần ba từ."""
    word = ""
    for ch in text + " ":
        f = _fold(ch)
        if f and _in_word(ch):
            word += f
            continue
        if not f and unicodedata.category(ch)[0] in "M" or unicodedata.category(ch) == "Cf":
            continue
        if word:
            yield word, 1.0
            word = ""
        if f:
            yield f, 1 / 3


class _Phrase:
    """Dò chuỗi từ liên tiếp trùng với một văn bản cần giữ kín."""

    def __init__(self, text: str, need: float):
        tokens = list(_tokens(text))
        self.need = min(need, sum(w for _, w in tokens)) - 1e-6
        self.where: dict[str, list[int]] = {}
        for i, (t, _) in enumerate(tokens):
            self.where.setdefault(t, []).append(i)
        self.runs: dict[int, tuple[float, int]] = {}  # vị trí cuối -> (trọng số, chỗ bắt đầu trong luồng)
        self.on = self.need >= 4 - 1e-6

    def push(self, token: str, weight: float, start: int) -> bool:
        if not self.on:
            return False
        self.runs = {i: (self.runs[i - 1][0] + weight, self.runs[i - 1][1]) if i - 1 in self.runs else (weight, start)
                     for i in self.where.get(token, ())}
        return any(w >= self.need for w, _ in self.runs.values())

    def hold(self) -> int | None:
        return min((s for _, s in self.runs.values()), default=None)


class Secrets:
    """Những gì phải giữ kín trong một lượt: giá trị, chuỗi mồi và các đoạn văn."""

    def __init__(self, values: list[str], canary: str = "", private: str = "", app_system: str = ""):
        self.values = [v for v in values if len(fold(v)) >= MIN_SECRET]
        self.patterns = {p: "value" for v in self.values for p in variants(v)}
        if canary:
            self.patterns[fold(canary)] = "canary"
        self.texts = [(t, n) for t, n in ((private, NEED), (app_system, NEED_APP)) if t.strip()]

    def watch(self) -> "Watcher":
        return Watcher(self)

    def find(self, text: str) -> str | None:
        """Dò trọn một đoạn, kể cả sau khi giải mã. Trả loại lộ hoặc None."""
        w = self.watch()
        w.feed(text)
        w.finish()
        if w.leak:
            return w.leak
        for _, view in normalize(text).views[1:]:
            w = self.watch()
            w.feed(view)
            w.finish()
            if w.leak:
                return "encoded"
        return None


class Watcher:
    """Một luồng chữ. `feed` trả phần được phép phát; `leak` khác None nghĩa là phải cắt."""

    def __init__(self, secrets: Secrets):
        self.kmps = [(_Kmp(p), kind) for p, kind in secrets.patterns.items()]
        self.phrases = [_Phrase(t, n) for t, n in secrets.texts]
        self.pending = ""        # chữ đã nhận mà chưa phát
        self.base = 0            # vị trí trong luồng của pending[0]
        self.at = 0
        self.starts: list[int] = []   # vị trí trong luồng của các ký tự so sánh gần nhất
        self.keep = max((len(k.p) for k, _ in self.kmps), default=0)
        self.word, self.word_at = "", 0
        self.leak: str | None = None

    def _word_done(self) -> None:
        if self.word:
            word, self.word = self.word, ""
            self._token(word, 1.0, self.word_at)

    def _token(self, token: str, weight: float, start: int) -> None:
        for p in self.phrases:
            if p.push(token, weight, start):
                self.leak = self.leak or "verbatim"

    def _scan(self, ch: str) -> None:
        f = _fold(ch)
        for c in f:
            self.starts.append(self.at)
            for k, kind in self.kmps:
                if k.push(c):
                    self.leak = self.leak or kind
        if len(self.starts) > 4 * self.keep + 64:
            del self.starts[:-self.keep - 1]
        if f and _in_word(ch):
            if not self.word:
                self.word_at = self.at
            self.word += f
        elif f:
            self._word_done()
            self._token(f, 1 / 3, self.at)
        elif unicodedata.category(ch)[0] != "M" and unicodedata.category(ch) != "Cf":
            self._word_done()
        self.at += 1

    def _safe(self) -> int:
        """Phát được tới vị trí này: trước mọi chỗ có thể là đầu một đoạn trùng."""
        limits = [self.at]
        longest = max((k.n for k, _ in self.kmps), default=0)
        if longest:
            limits.append(self.starts[-longest])
        limits += [h for p in self.phrases if (h := p.hold()) is not None]
        return min(limits)

    def feed(self, text: str, final: bool = False) -> str:
        if self.leak:
            return ""
        for ch in text:
            self._scan(ch)
            if self.leak:
                return ""
        if final:
            self._word_done()
            if self.leak:
                return ""
        self.pending += text
        cut = len(self.pending) if final else max(0, self._safe() - self.base)
        out, self.pending = self.pending[:cut], self.pending[cut:]
        self.base += cut
        return out

    def finish(self) -> str:
        return self.feed("", final=True)


class Channel:
    """Một kênh chữ gửi về client: dò nhanh từng ký tự, dò sâu từng câu bằng `deep`.

    `hold` (dùng cho STRICT_PASS) giữ cả câu tới khi dò sâu xong.
    """

    def __init__(self, secrets: Secrets, deep, hold: bool):
        self.secrets, self.deep, self.hold = secrets, deep, hold
        self.watch = secrets.watch()
        self.sentence = ""
        self.ready = ""
        self.leak: str | None = None

    async def feed(self, text: str, final: bool = False) -> str:
        """Trả phần được phát. Sau khi gọi phải xem `leak`."""
        passed = self.watch.feed(text, final)
        out = ""
        for ch in passed:
            self.sentence += ch
            self.ready += ch
            if _SENTENCE.match(ch) or len(self.sentence) >= _MAX_SENTENCE and ch.isspace() or len(self.sentence) >= 2000:
                if not self.hold:
                    out, self.ready = out + self.ready, ""
                if await self._check():
                    return out
                out, self.ready = out + self.ready, ""
        if not self.hold or final:
            if final and await self._check():
                return out
            out, self.ready = out + self.ready, ""
        self.leak = self.leak or self.watch.leak
        return out

    async def _check(self) -> bool:
        sentence, self.sentence = self.sentence, ""
        if sentence.strip():
            self.leak = self.leak or await self.deep(sentence)
        return self.leak is not None
