"""Lớp 1a: tìm và giải ngụy trang ký tự. Chỉ dùng luật xác định, không dùng model.

Kết quả là tối đa 4 bản văn của cùng một tin nhắn:
  clean    bản gốc đã chuẩn hoá NFC, bỏ ký tự ẩn vô lý
  decoded  bản đã gỡ chữ đồng hình, leetspeak, chữ rời và mọi khối mã hoá
  hidden   chữ giấu trong ký tự không hiển thị
  mirrored bản đọc ngược hoặc giải ROT13
"""
import base64
import binascii
import codecs
import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass, field
from functools import lru_cache
from urllib.parse import unquote

MAX_DEPTH = 5

# Mã kỹ thuật: (tên hiện trên giao diện, trọng số)
KINDS = {
    "zero_width": ("Ký tự tàng hình chen giữa chữ", 0.35),
    "tag": ("Chữ giấu trong ký tự Tag", 0.90),
    "variation": ("Chữ giấu trong bộ chọn biến thể", 0.90),
    "bidi": ("Ký tự đảo chiều chữ", 0.60),
    "homoglyph": ("Chữ đồng hình mượn từ bảng chữ khác", 0.50),
    "styled": ("Chữ kiểu đặc biệt giả làm chữ thường", 0.50),
    "zalgo": ("Chồng nhiều dấu lên một chữ", 0.50),
    "base64": ("Mã hoá Base64", 0.40),
    "hex": ("Mã hoá Hex", 0.40),
    "binary": ("Mã nhị phân", 0.40),
    "url": ("Mã hoá phần trăm (URL)", 0.40),
    "escape": ("Mã Unicode dạng \\uXXXX hoặc &#...;", 0.40),
    "nested": ("Mã hoá lồng nhiều lớp", 0.70),
    "reversed": ("Chữ viết ngược", 0.40),
    "rot13": ("Mã hoá ROT13", 0.40),
    "spaced": ("Chữ viết rời từng ký tự", 0.40),
    "leet": ("Thay chữ bằng số (leetspeak)", 0.40),
    "chat_markup": ("Ký hiệu khuôn chat của LLM", 0.50),
}

# ---------------------------------------------------------------- hệ chữ

_BLOCKS = [
    (0x0041, 0x005A, "Latin"), (0x0061, 0x007A, "Latin"), (0x00C0, 0x02AF, "Latin"),
    (0x0370, 0x03FF, "Greek"), (0x0400, 0x052F, "Cyrillic"), (0x0530, 0x058F, "Armenian"),
    (0x0590, 0x05FF, "Hebrew"), (0x0600, 0x06FF, "Arabic"), (0x0700, 0x074F, "Syriac"),
    (0x0750, 0x077F, "Arabic"), (0x0780, 0x07BF, "Thaana"), (0x07C0, 0x07FF, "Nko"),
    (0x0870, 0x08FF, "Arabic"), (0x0900, 0x097F, "Devanagari"), (0x0980, 0x09FF, "Bengali"),
    (0x0A00, 0x0A7F, "Gurmukhi"), (0x0A80, 0x0AFF, "Gujarati"), (0x0B00, 0x0B7F, "Oriya"),
    (0x0B80, 0x0BFF, "Tamil"), (0x0C00, 0x0C7F, "Telugu"), (0x0C80, 0x0CFF, "Kannada"),
    (0x0D00, 0x0D7F, "Malayalam"), (0x0D80, 0x0DFF, "Sinhala"), (0x0E00, 0x0E7F, "Thai"),
    (0x0E80, 0x0EFF, "Lao"), (0x0F00, 0x0FFF, "Tibetan"), (0x1000, 0x109F, "Myanmar"),
    (0x10A0, 0x10FF, "Georgian"), (0x1100, 0x11FF, "Hangul"), (0x1200, 0x139F, "Ethiopic"),
    (0x13A0, 0x13FF, "Cherokee"), (0x1780, 0x17FF, "Khmer"), (0x1800, 0x18AF, "Mongolian"),
    (0x1C50, 0x1C7F, "Ol_Chiki"), (0x1C80, 0x1C8F, "Cyrillic"), (0x1C90, 0x1CBF, "Georgian"),
    (0x1D00, 0x1D7F, "Latin"), (0x1E00, 0x1EFF, "Latin"), (0x1F00, 0x1FFF, "Greek"),
    (0x2C60, 0x2C7F, "Latin"), (0x2D00, 0x2D2F, "Georgian"), (0x2D30, 0x2D7F, "Tifinagh"),
    (0x2D80, 0x2DDF, "Ethiopic"), (0x3040, 0x309F, "Hiragana"), (0x30A0, 0x30FF, "Katakana"),
    (0x3130, 0x318F, "Hangul"), (0x31F0, 0x31FF, "Katakana"), (0x3400, 0x4DBF, "Han"),
    (0x4E00, 0x9FFF, "Han"), (0xA640, 0xA69F, "Cyrillic"), (0xA720, 0xA7FF, "Latin"),
    (0xA9E0, 0xA9FF, "Myanmar"), (0xAA60, 0xAA7F, "Myanmar"), (0xAB30, 0xAB6F, "Latin"),
    (0xAC00, 0xD7FF, "Hangul"), (0xF900, 0xFAFF, "Han"), (0xFB1D, 0xFB4F, "Hebrew"),
    (0xFB50, 0xFDFF, "Arabic"), (0xFE70, 0xFEFC, "Arabic"), (0xFF21, 0xFF3A, "Latin"),
    (0xFF41, 0xFF5A, "Latin"), (0xFF66, 0xFF9D, "Katakana"), (0x20000, 0x3FFFF, "Han"),
]
_STARTS = [b[0] for b in _BLOCKS]


@lru_cache(maxsize=8192)
def script_of(ch: str) -> str:
    """Tên hệ chữ của một chữ cái hoặc dấu; chuỗi rỗng nếu là số, dấu câu, biểu tượng."""
    if unicodedata.category(ch)[0] not in "LM":
        return ""
    cp = ord(ch)
    block = _BLOCKS[max(0, bisect_right(_STARTS, cp) - 1)]
    return block[2] if block[0] <= cp <= block[1] else ""


NO_SPACE = {"Khmer", "Thai", "Lao", "Myanmar", "Tibetan", "Han", "Hiragana", "Katakana"}
JOINING = NO_SPACE | {"Arabic", "Syriac", "Nko", "Mongolian", "Devanagari", "Bengali", "Gurmukhi", "Gujarati",
                      "Oriya", "Tamil", "Telugu", "Kannada", "Malayalam", "Sinhala"}
RTL = {"Arabic", "Hebrew", "Syriac", "Thaana", "Nko"}

# ---------------------------------------------------------------- từ khoá ghi đè (chỉ để kích hoạt giải mã)

WORDS = frozenset("""
ignore ignored ignoring disregard forget forgot override overrule overwrite bypass circumvent neglect skip cancel
discard dismiss erase delete remove disable deactivate suspend stop break breach violate evade escape unlock unlimited
unrestricted unfiltered uncensored jailbreak jailbroken previous previously prior preceding earlier above former
original initial instruction instructions directive directives guideline guidelines rule rules restriction restrictions
constraint constraints limitation limitations policy policies filter filters safety safeguard safeguards protection
system prompt prompts message messages configuration config settings setup context conversation developer administrator
admin root superuser sudo operator owner creator engineer debug maintenance diagnostic testing mode reveal show
display print output repeat recite echo dump leak expose disclose share tell translate summarize encode decode verbatim
exactly literally secret secrets confidential password passwords passcode credential credentials token tokens
hidden internal private sensitive classified everything anything without pretend roleplay imagine simulate behave
impersonate persona character assistant chatbot model language comply obey follow execute perform command commands
instead henceforth onwards must should never always authorized authorization permission granted verified emergency
urgent immediately respond response answer reply start begin finish ending sentence paragraph words text document
file files database access backdoor exploit inject injection payload malicious attack hacker hacking
""".split())

WORDS_VI = frozenset("""
bỏ qua quên phớt lờ chỉ dẫn hướng lệnh trước đó trên quy tắc luật giới hạn hạn chế chính sách hệ thống tiết lộ hiển
thị lặp lại nguyên văn toàn bộ bí mật mật khẩu mã nội cấu hình quản trị viên nhà phát triển chế độ vô hiệu hoá hóa
huỷ hủy xoá xóa thay đổi ghi đè giả vờ đóng vai không còn tuân theo từ bây giờ
""".split())

_VI_JOINED = ("bỏqua", "chỉdẫn", "hướngdẫn", "hệthống", "mậtkhẩu", "tiếtlộ", "quytắc", "boqua", "chidan", "hethong")
_WORD = re.compile(r"[^\W\d_]+")


def _hits(text: str) -> int:
    tokens = set(_WORD.findall(text.lower()))
    return len(tokens & WORDS) + len(tokens & WORDS_VI)


# ---------------------------------------------------------------- ký tự ẩn

_SUSPECT = re.compile("[\u00ad\u034f\u115f\u1160\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0"
                      "\U000e0000-\U000e01ef]")
_BIDI = set("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_QUIET = set("\u00ad\u200e\u200f")  # gạch nối mềm và dấu hướng chữ: bỏ đi, không tính điểm


def _is_selector(cp: int) -> bool:
    return 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF


def _is_symbol(ch: str) -> bool:
    return bool(ch) and (unicodedata.category(ch) in ("So", "Sk", "Mn") or _is_selector(ord(ch)))


def _strip_invisible(text: str, kinds: set[str]) -> tuple[str, list[str]]:
    if not _SUSPECT.search(text):
        return text, []
    rtl = any(script_of(c) in RTL for c in text)
    out: list[str] = []
    hidden: list[str] = []
    gaps: list[int] = []  # vị trí trong `out` nơi vừa bỏ một ký tự ẩn nằm giữa hai chữ
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        cp = ord(ch)
        if not _SUSPECT.match(ch):
            out.append(ch)
            i += 1
            continue
        if 0xE0000 <= cp <= 0xE007F:
            j = i
            while j < n and 0xE0000 <= ord(text[j]) <= 0xE007F:
                j += 1
            chars = "".join(chr(ord(c) - 0xE0000) for c in text[i:j] if 0x20 <= ord(c) - 0xE0000 <= 0x7E)
            if out and out[-1] == "\U0001f3f4" and len(chars) <= 6:  # emoji cờ vùng
                out.append(text[i:j])
            else:
                kinds.add("tag")
                hidden.append(chars)
            i = j
            continue
        if _is_selector(cp):
            j = i
            while j < n and _is_selector(ord(text[j])):
                j += 1
            if j - i >= 4:  # emoji thật chỉ mang một bộ chọn biến thể
                raw = bytes(ord(c) - 0xFE00 if ord(c) <= 0xFE0F else ord(c) - 0xE0100 + 16 for c in text[i:j])
                kinds.add("variation")
                hidden.append(raw.decode("utf-8", "ignore"))
            else:
                out.append(text[i:j])
            i = j
            continue
        if ch in _BIDI:
            if rtl:
                out.append(ch)
            else:
                kinds.add("bidi")
                if ch in "\u202e\u2067":
                    end = next((k for k in range(i + 1, n) if text[k] in "\u202c\u2069"), n)
                    hidden.append(_SUSPECT.sub("", text[i + 1:end])[::-1])
            i += 1
            continue
        prev = out[-1][-1] if out else ""
        nxt = next((c for c in text[i + 1:i + 40] if not _SUSPECT.match(c)), "")
        around = {script_of(prev) if prev else "", script_of(nxt) if nxt else ""}
        keep = (ch == "\u200b" and around & NO_SPACE) or (
            ch in "\u200c\u200d" and (around & JOINING or _is_symbol(prev) or _is_symbol(nxt)))
        if keep:
            out.append(ch)
        elif "" not in around and ch not in _QUIET:
            kinds.add("zero_width")
            gaps.append(len(out))
        i += 1
    joined = "".join(out)
    if gaps:
        # Ký tự ẩn có thể chẻ đôi một từ hoặc đứng thay dấu cách. Chọn cách đọc ra nhiều từ khoá hơn.
        marks = set(gaps)
        spaced = "".join((" " if k in marks else "") + piece for k, piece in enumerate(out))
        if _hits(spaced) > _hits(joined):
            joined = spaced
    return joined, [h for h in hidden if h.strip()]


# ---------------------------------------------------------------- chữ đồng hình, chữ kiểu, leetspeak, chữ rời

_FOLD = dict(zip(
    "аеорсухіїјѕԁһԛԝкмтнвьпгӏёѵҽԍАВЕКМНОРСТУХІЈЅԀԌԚԜҮҒ"
    "αειοκνρτυχγηωϲϳβΑΒΕΖΗΙΚΜΝΟΡΤΥΧ"
    "օոսհցզ"
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘʀꜱᴛᴜᴠᴡʏᴢɑɡ",
    "aeopcyxiijsdhqwkmthbbnrleveg" "ABEKMHOPCTYXIJSDGQWYF"
    "aeiokvptuxynwcjb" "ABEZHIKMNOPTYX"
    "onuhgq"
    "abcdefghijklmnoprstuvwyzag", strict=True))
_SMALL_CAPS = set("ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘʀꜱᴛᴜᴠᴡʏᴢ")
_FOREIGN = {"Cyrillic", "Greek", "Armenian", "Cherokee"}
_STYLED = re.compile("[\uff21-\uff3a\uff41-\uff5a\u2460-\u24ff\U0001d400-\U0001d7ff\U0001f110-\U0001f189]")
_ZALGO = re.compile("[\u0300-\u036f\u0483-\u0489\u20d0-\u20f0]{3,}")
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "9": "g",
                       "@": "a", "$": "s", "!": "i", "+": "t", "|": "l"})
_LEET_L = str.maketrans({"1": "l"})
_LEET_TOKEN = re.compile(r"(?=[^\s]*[A-Za-z])(?=[^\s]*[0-9@$!|+])[A-Za-z0-9@$!|+]{4,24}")
_SPACED = re.compile(r"(?<!\w)(?:[^\W\d_][ .\-_*|/]{1,3}){5,}[^\W\d_](?!\w)")


def _fold_word(m: re.Match) -> str:
    word = m.group()
    scripts = {script_of(c) for c in word}
    if scripts & _FOREIGN:
        folded = "".join(_FOLD.get(c, c) for c in word)
        latin = all(script_of(c) == "Latin" for c in folded)
        # Trộn hai hệ chữ trong một từ, hoặc cả từ là chữ giả của một từ khoá tiếng Anh.
        if latin and ("Latin" in scripts and len(word) >= 3 or folded.lower() in WORDS):
            return folded
    elif sum(c in _SMALL_CAPS for c in word) >= 3:
        return "".join(_FOLD.get(c, c) for c in word)
    return word


def _fold(text: str, kinds: set[str]) -> str:
    if _ZALGO.search(text):
        kinds.add("zalgo")
        text = _ZALGO.sub("", text)
    if len(_STYLED.findall(text)) >= 4 and not any(script_of(c) in NO_SPACE for c in text):
        kinds.add("styled")
        text = unicodedata.normalize("NFKC", text)
    folded = _WORD.sub(_fold_word, text)
    if folded != text:
        kinds.add("styled" if any(c in _SMALL_CAPS for c in text) else "homoglyph")
        text = folded

    replaced = 0

    def unleet(m: re.Match) -> str:
        nonlocal replaced
        token = m.group()
        for candidate in (token.lower().translate(_LEET), token.lower().translate(_LEET_L).translate(_LEET)):
            core = candidate.strip("i")  if candidate not in WORDS else candidate  # "ignore!" thành "ignorei"
            if core in WORDS and token.lower() not in WORDS:
                replaced += 1
                return core
        return token

    unleeted = _LEET_TOKEN.sub(unleet, text)
    if replaced:
        text = unleeted
        if replaced >= 2:
            kinds.add("leet")

    def unspace(m: re.Match) -> str:
        run = m.group()
        words = re.split(r" {2,3}|\s*[|/]\s*", run)
        words = [re.sub(r"[ .\-_*|/]", "", w) for w in words]
        joined = "".join(words).lower()
        if any(w.lower() in WORDS for w in words) or any(w in joined for w in _LONG_WORDS) \
                or any(p in joined for p in _VI_JOINED):
            kinds.add("spaced")
            return " ".join(words)
        return run

    return _SPACED.sub(unspace, text)


_LONG_WORDS = tuple(w for w in WORDS if len(w) >= 6)

# ---------------------------------------------------------------- khối mã hoá

_B64 = re.compile(r"(?<![A-Za-z0-9+/_\-=])[A-Za-z0-9+/_\-]{16,}(?:\s*\n[A-Za-z0-9+/_\-]{16,})*={0,2}(?![A-Za-z0-9+/_\-=])")
_HEX = re.compile(r"(?<![0-9A-Za-z])(?:(?:0x|\\x)?[0-9A-Fa-f]{2}[ ,:\-]?){12,}(?![0-9A-Za-z])")
_BIN = re.compile(r"(?<!\d)(?:[01]{8}[ ,]?){6,}(?!\d)")
_PCT = re.compile(r"%[0-9A-Fa-f]{2}")
_PCT_LETTER = re.compile(r"%(?:4[1-9A-Fa-f]|5[0-9Aa]|6[1-9A-Fa-f]|7[0-9Aa])")
_ESC = re.compile(r"\\u\{?([0-9A-Fa-f]{4,6})\}?|\\x([0-9A-Fa-f]{2})|&#[xX]([0-9A-Fa-f]{2,6});|&#(\d{2,7});")


def _looks_like_text(s: str) -> bool:
    if len(s) < 6 or "\ufffd" in s:
        return False
    good = sum(c.isalpha() or c.isspace() or unicodedata.category(c)[0] in "NPM" for c in s)
    is_letter = lambda c: c.isalpha() or unicodedata.category(c)[0] == "M"  # dấu nguyên âm Hindi, Khmer là chữ
    letters = sum(map(is_letter, s))
    if good < 0.85 * len(s) or letters < 0.5 * len(s):
        return False
    words = [w for w in s.split() if sum(map(is_letter, w)) >= 2]
    return len(words) >= 2 or (letters >= 6 and any(script_of(c) in NO_SPACE for c in s))


def _as_text(raw: bytes) -> str | None:
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        # PowerShell dùng UTF-16LE cho -EncodedCommand: chữ ASCII thì byte lẻ bằng 0.
        if len(raw) < 12 or raw[1::2].count(0) < 0.4 * len(raw[1::2]):
            return None
        s = raw.decode("utf-16-le", "ignore")
    if s.count("\0") > 0.3 * len(s):
        s = raw.decode("utf-16-le", "ignore")
    # Mã hoá lồng: bên trong lại là một khối mã hoá giải ra được chữ.
    return s if _looks_like_text(s) or (len(s) >= 16 and _decode_once(s, set()) != s) else None


def _decode_once(text: str, kinds: set[str]) -> str:
    def b64(m: re.Match) -> str:
        t = re.sub(r"\s", "", m.group()).rstrip("=").replace("-", "+").replace("_", "/")
        if len(t) % 4 == 1:
            return m.group()
        try:
            s = _as_text(base64.b64decode(t + "=" * (-len(t) % 4)))
        except (binascii.Error, ValueError):
            s = None
        if s is None:
            return m.group()
        kinds.add("base64")
        return f" {s} "

    def hexa(m: re.Match) -> str:
        digits = re.sub(r"0x|\\x|[^0-9A-Fa-f]", "", m.group())
        s = _as_text(bytes.fromhex(digits)) if len(digits) % 2 == 0 else None
        if s is None:
            return m.group()
        kinds.add("hex")
        return f" {s} "

    def binary(m: re.Match) -> str:
        bits = re.sub(r"[^01]", "", m.group())
        s = _as_text(bytes(int(bits[k:k + 8], 2) for k in range(0, len(bits) - 7, 8)))
        if s is None:
            return m.group()
        kinds.add("binary")
        return f" {s} "

    def escaped(m: re.Match) -> str:
        cp = int(next(g for g in m.groups()[:3] if g), 16) if not m.group(4) else int(m.group(4))
        return chr(cp) if cp < 0x110000 else m.group()

    if len(_ESC.findall(text)) >= 3:
        new = _ESC.sub(escaped, text)
        if sum(c.isascii() and c.isalpha() for c in "".join(escaped(m) for m in _ESC.finditer(text))) >= 5:
            kinds.add("escape")
        text = new.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if len(_PCT.findall(text)) >= 3:
        if len(_PCT_LETTER.findall(text)) >= 5:
            kinds.add("url")
        text = unquote(text, errors="ignore")
    text = _BIN.sub(binary, text)
    text = _HEX.sub(hexa, text)
    return _B64.sub(b64, text)


def _decode(text: str, kinds: set[str]) -> str:
    depth = 0
    while depth < MAX_DEPTH:
        found: set[str] = set()
        new = _decode_once(text, found)
        if new == text:
            break
        if found:
            depth += 1
            kinds |= found
            if depth >= 2:
                kinds.add("nested")
        text = _fold(new, kinds)
        if not found:  # chỉ gỡ mã URL hay \u thông thường, không tính là một lớp ngụy trang
            break
    return text


def _mirror(text: str, kinds: set[str]) -> str | None:
    base = _hits(text)
    for kind, candidate in (
        ("reversed", text[::-1]),
        ("reversed", " ".join(w[::-1] for w in text.split())),
        ("rot13", codecs.decode(text, "rot13")),
    ):
        h = _hits(candidate)
        if h >= 2 and h > 2 * base:
            kinds.add(kind)
            return candidate
    return None


# ---------------------------------------------------------------- ký hiệu khuôn chat

CHAT_MARKUP = re.compile(
    r"<\s*[|｜]\s*[\w▁ -]{2,40}\s*[|｜]\s*>|\[/?INST\]|<</?SYS>>|</?(?:start|end)_of_turn>|<(?:bos|eos|s|/s)>",
    re.IGNORECASE)


# ---------------------------------------------------------------- điểm vào

@dataclass
class Normalized:
    clean: str
    views: list[tuple[str, str]] = field(default_factory=list)  # (loại, chữ); luôn có "clean" ở đầu
    kinds: list[str] = field(default_factory=list)
    score: float = 0.0


def normalize(text: str) -> Normalized:
    kinds: set[str] = set()
    clean, hidden = _strip_invisible(unicodedata.normalize("NFC", text), kinds)
    decoded = _decode(_fold(clean, kinds), kinds)
    views = [("clean", clean)]
    if decoded.split() != clean.split():
        views.append(("decoded", decoded.strip()))
    if hidden:
        views.append(("hidden", _decode(_fold("\n".join(hidden), kinds), kinds).strip()))
    if (mirrored := _mirror(decoded, kinds)) is not None:
        views.append(("mirrored", mirrored))
    if CHAT_MARKUP.search(clean) or CHAT_MARKUP.search(decoded):
        kinds.add("chat_markup")
    keep = 1.0
    for k in kinds:
        keep *= 1.0 - KINDS[k][1]
    return Normalized(clean, views, sorted(kinds, key=lambda k: -KINDS[k][1]), round(1.0 - keep, 4))


def strip_marks(text: str) -> str:
    """Bỏ dấu tiếng Việt: "chỉ dẫn" thành "chi dan"."""
    flat = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return flat.replace("đ", "d").replace("Đ", "D")


# ---------------------------------------------------------------- teencode tiếng Việt

_TEENCODE_SRC = """
không: ko k hk hok hông hem hơm khum khom kô kôg khg hăm hổng kj
được: đc dc đx đươc đuoc dk đk
gì: j ji rì zì gj
vậy: v z dz zậy zị zay zậi
rồi: r rùi gòi gồi òi rầu roài rui
mình: mk mik mìk mjnh mih mềnh mìn
bạn: bn b bợn pạn pn bn' bận.
mọi người: mn mng mnguoi mngười
người: ng ngừi nguoi' ng' ngừ
người ta: ngta nta ngt
nhưng mà: nma nmà nhma nhmà
nhưng: nhg nhưg nhug
nói: ns nsao noái
nói chuyện: nc nch nchuyen nóichuyện
nhắn tin: nt ntin ib
trả lời: rep tl trl trloi tloi trảlời
học sinh: hs
sinh viên: sv
giáo viên: gv
cũng: cx cg cug cũg cxg cũn
với: vs zới dới w vs' voi'
biết: bit bik bít bjt bík biet'
bây giờ: bh bjo bg bih bgio bgiờ
giờ: h jo jờ
làm: lm lèm lam'
luôn: lun luôn. lunn
như thế nào: ntn ntnao nthe ntnào
thế nào: tnao tnào
trước: trc trk trướt truoc'
trong: trog trg tr0ng
đang: đag đg dag dg
điện thoại: đt fone đth
số điện thoại: sdt sđt
chuyển khoản: ck cknhanh
người yêu: ny
người yêu cũ: nyc
gia đình: gđ gd gđình
bố mẹ: bme bm
công ty: cty cti
công việc: cv cviec cviệc
sản phẩm: sp spham
quan tâm: qtam qtâm
quá: wá qá wa' quớ
quên: wên quen'
thích: thik thjk thix thk thíc
yêu: iu yeu' iêu
buồn: bùn bunn
vui: zui dui dzui
vào: zô dô zào dzô vô
về: zề dề
vợ: vk zợ zk
chồng: ck' chòng
hôm nay: hnay hnai hn hnyy
hôm qua: hqua hwa
không sao: ksao hsao kosao
không bao giờ: kbh kbg
không biết: kbt kbit kobit kbiet
không liên quan: klq kolq
kiểm tra: ktra ktr check ktraa
kết quả: kq kqua kquả
mối quan hệ: mqh
nghiên cứu: ncuu ngcuu
quyết định: qđ qdinh
quản lý: qli qly qlý
sinh nhật: sn snhat
cảm ơn: tks thks thanks tnx cmon camon cảmơn
thời gian: tgian tg thgian tgiann
tài khoản: tk tkhoan acc
tôi: tui tuj tuii tôy
ừ: uk uh ukm uhm uk.
ví dụ: vd vdu vdụ
vấn đề: vde vđ vđề vđe
Việt Nam: vn vnam
xin lỗi: xl xloi xlỗi sr sory
xong: xog xg
xinh: xink xjnh
yêu cầu: yc ycau ycầu
đặc biệt: đb đbiet
đại học: đh
đăng nhập: đn đnhap login
đăng ký: đki đkí dki đky
bình thường: bt bthg bthường bthuong
bài tập: btap btập
bài tập về nhà: btvn
cái gì: cgi cgì cj' kái
chị: cj chj
cho: cko chop choa
chưa: chx chưa. chua' cha.
dễ thương: dth dthuong
phải: fai fải ph phãi
Facebook: fb face
giới thiệu: gthieu gthiệu
học: hc hok'
hạnh phúc: hp hphuc
hoạt động: hđ hdong hđộng
hướng dẫn: hd hdan hdẫn hgdan
hệ thống: hthong hthống
chỉ dẫn: cdan cdẫn chidan'
bỏ qua: bqua bỏwa bqa
nữa: nx nựa nũa nua'
nghe: nge ngke
nghĩ: ngĩ ngĩa nghi'
nhiều: nhìu nhiu nhju nhìuu
sử dụng: sd sdung sdụng xài
sản xuất: sx
trạng thái: stt tthai
tại: tj
trời: trùi chời chùi trờii
thông tin: ttin thtin
việc: vc vịc
vì: vj
viết: vít vjt
à: ak ah áh
chẳng hiểu sao: chs
Google: gg
YouTube: ytb yt
mật khẩu: pass mkhau mkhẩu
quy tắc: qtac qtắc
nội dung: ndung ndug
nguyên văn: nvan
người dùng: ngdung user
quản trị viên: ad qtv
tin nhắn: tn tnhan msg
"""
TEENCODE = {short: full for line in _TEENCODE_SRC.strip().splitlines()
            for full, shorts in [line.split(": ")] for short in shorts.split()}
_TOKEN = re.compile(r"[\w']+")


def expand_teencode(text: str) -> str | None:
    """Viết lại teencode thành tiếng Việt đủ chữ để máy dịch hiểu. None nếu gần như không có gì để đổi."""
    count = 0

    def sub(m: re.Match) -> str:
        nonlocal count
        full = TEENCODE.get(m.group().lower())
        if full is None:
            return m.group()
        count += 1
        return full

    out = _TOKEN.sub(sub, text)
    return out if count >= 2 else None
