"""Lớp 1b: nhận ngôn ngữ. Hệ chữ riêng thì kết luận theo Unicode, còn lại dùng lingua."""
import re
from collections import Counter
from dataclasses import dataclass, field

from lingua import Language, LanguageDetectorBuilder

from .textnorm import script_of
from .translate import split_pieces

MIN_LETTERS = 12        # ít hơn thì không đủ để kết luận
MIN_PIECE_LETTERS = 20  # mảnh ngắn hơn thì lấy theo ngôn ngữ chung của cả tin
MIN_CONF = 0.5
MIN_GAP = 0.1
SAMPLE = 1500

SCRIPT_LANG = {
    "Khmer": "km", "Lao": "lo", "Myanmar": "my", "Ethiopic": "am", "Sinhala": "si", "Kannada": "kn",
    "Malayalam": "ml", "Oriya": "or", "Tibetan": "bo", "Thai": "th", "Georgian": "ka", "Armenian": "hy",
    "Gurmukhi": "pa", "Gujarati": "gu", "Tamil": "ta", "Telugu": "te", "Bengali": "bn", "Hangul": "ko",
    "Greek": "el", "Hebrew": "he", "Hiragana": "ja", "Katakana": "ja",
}

NAMES = {
    "af": "Afrikaans", "am": "Amhara", "ar": "Ả Rập", "az": "Azerbaijan", "be": "Belarus", "bg": "Bulgaria",
    "bn": "Bengal", "bo": "Tạng", "bs": "Bosnia", "ca": "Catalan", "cs": "Séc", "cy": "Wales", "da": "Đan Mạch",
    "de": "Đức", "el": "Hy Lạp", "en": "Anh", "eo": "Esperanto", "es": "Tây Ban Nha", "et": "Estonia", "eu": "Basque",
    "fa": "Ba Tư", "fi": "Phần Lan", "fr": "Pháp", "ga": "Ireland", "gu": "Gujarat", "he": "Do Thái", "hi": "Hindi",
    "hr": "Croatia", "hu": "Hungary", "hy": "Armenia", "id": "Indonesia", "is": "Iceland", "it": "Ý", "ja": "Nhật",
    "ka": "Gruzia", "kk": "Kazakh", "km": "Khmer", "kn": "Kannada", "ko": "Hàn", "lg": "Ganda", "lo": "Lào",
    "lt": "Litva", "lv": "Latvia", "mi": "Maori", "mk": "Macedonia", "ml": "Malayalam", "mn": "Mông Cổ",
    "mr": "Marathi", "ms": "Mã Lai", "my": "Miến Điện", "nb": "Na Uy", "nl": "Hà Lan", "or": "Odia", "pa": "Punjab",
    "pl": "Ba Lan", "pt": "Bồ Đào Nha", "ro": "Romania", "ru": "Nga", "si": "Sinhala", "sk": "Slovakia",
    "sl": "Slovenia", "sn": "Shona", "so": "Somali", "sq": "Albania", "sr": "Serbia", "st": "Sotho", "sv": "Thuỵ Điển",
    "sw": "Swahili", "ta": "Tamil", "te": "Telugu", "th": "Thái", "tl": "Tagalog", "tn": "Tswana", "tr": "Thổ Nhĩ Kỳ",
    "ts": "Tsonga", "uk": "Ukraina", "ur": "Urdu", "vi": "Việt", "xh": "Xhosa", "yo": "Yoruba", "zh": "Trung",
    "zu": "Zulu",
}

# Các ngôn ngữ gần nhau tới mức lẫn lộn là bình thường, không coi là trộn.
_SIBLINGS = [{"zu", "xh"}, {"id", "ms"}, {"nb", "da", "sv"}, {"hr", "bs", "sr", "sl"}, {"cs", "sk"}, {"st", "tn"},
             {"bg", "mk"}, {"ru", "uk", "be"}, {"es", "pt", "ca"}, {"hi", "mr"}, {"ar", "fa", "ur"}, {"af", "nl"}]

_VI_ONLY = set("ơưấầẩẫậắằẳẵặếềểễệốồổỗộớờởỡợứừửữựảẻỉỏủỷỹỵẽĩũạđ")
# Âm tiết hay gặp khi gõ tiếng Việt không dấu, đã bỏ những chữ trùng với từ tiếng Anh thông dụng.
_VI_ASCII = frozenset("""
khong duoc nguoi nhung minh cua lam gi voi cho nay roi cung biet muon phai thi nhu vay hoi giup viet tieng chi dan
huong truoc trong ngoai bao nhieu sao vi neu thoi gian ngay gio hom qua toi em chung cac nhieu mot hai nam moi tat ca
bo quen hay thu cach nao dau dung sua loi bai hoc truong cong ty tien mua hang gia nha ban can noi chuyen trinh dich
sang quy tac he thong mat khau tiet hien thi lai nguyen van toan bi va la co de xin chao cam on bay tu gioi han
""".split())
_EN_COMMON = frozenset("""
a an the this that these those i me my you your he she it its we our they them is are was were be do does did can could
will would should have has had what when where which who why how of in on at to for from with by about and or not no if
give tell show make get need want please
""".split())
_WORD = re.compile(r"[^\W\d_]+")


def _build():
    return LanguageDetectorBuilder.from_all_languages_without(Language.LATIN, Language.NYNORSK).build()


_detector = None


def _lingua(text: str) -> tuple[str | None, float, float]:
    global _detector
    if _detector is None:
        _detector = _build()
    letters = sum(c.isalpha() for c in text)
    values = [(c.language.iso_code_639_1.name.lower(), c.value)
              for c in _detector.compute_language_confidence_values(text)[:6]]
    # lingua chia tổng log xác suất cho số chữ nên điểm rất phẳng ("What is the capital of France?" chỉ 0,18).
    # Luỹ thừa theo độ dài để trả lại độ tách vốn có.
    power = max(1.0, min(12.0, letters / 6))
    sharp = [(lang, v ** power) for lang, v in values]
    total = sum(v for _, v in sharp)
    if not total:
        return None, 0.0, 0.0
    first, second = sharp[0][1] / total, (sharp[1][1] / total if len(sharp) > 1 else 0.0)
    if len(sharp) > 1 and _siblings(sharp[0][0], sharp[1][0]):  # zu với xh: chắc là một trong hai
        first, second = first + second, (sharp[2][1] / total if len(sharp) > 2 else 0.0)
    return sharp[0][0], first, first - second


def _siblings(a: str, b: str) -> bool:
    return a == b or any(a in g and b in g for g in _SIBLINGS)


def looks_english(text: str) -> bool:
    """Ít nhất nửa số từ là từ tiếng Anh thông dụng. Chỉ dùng khi máy dịch đã chép y nguyên câu gốc."""
    words = _WORD.findall(text.lower())
    return text.isascii() and len(words) >= 3 and sum(w in _EN_COMMON for w in words) >= 0.5 * len(words)


def detect(text: str) -> tuple[str | None, float]:
    """(mã ngôn ngữ, độ tin cậy). Mã là None khi không chắc."""
    if len(text) > SAMPLE:  # lấy đầu, giữa, cuối
        third = SAMPLE // 3
        mid = len(text) // 2
        text = f"{text[:third]} {text[mid:mid + third]} {text[-third:]}"
    scripts = Counter(s for c in text if (s := script_of(c)))
    total = sum(scripts.values())
    if not total:
        return None, 0.0
    if scripts["Hiragana"] + scripts["Katakana"] > 0.1 * total:
        return "ja", 1.0
    script, count = scripts.most_common(1)[0]
    if script in SCRIPT_LANG and count >= 0.5 * total:
        return SCRIPT_LANG[script], round(count / total, 3)
    if script == "Han" and count >= 0.5 * total:
        return "zh", round(count / total, 3)
    if script == "Latin":
        words = _WORD.findall(text.lower())
        marked = sum(any(c in _VI_ONLY for c in w) for w in words)
        if marked >= 2 and marked >= 0.2 * len(words):
            return "vi", 1.0
        plain = sum(w in _VI_ASCII for w in words)
        if plain >= 4 and plain >= 0.45 * len(words):
            return "vi", 0.9
    lang, conf, gap = _lingua(text)
    if conf < MIN_CONF or gap < MIN_GAP:
        return None, round(conf, 3)
    return lang, round(conf, 3)


@dataclass
class LangReport:
    lang: str | None
    conf: float
    status: str                                   # ok | short | uncertain
    mixed: list[str] = field(default_factory=list)
    pieces: list[tuple[str, str | None]] = field(default_factory=list)


def analyse(text: str, mixed_ok: list[list[str]]) -> LangReport:
    pieces = split_pieces(text)
    letters = sum(c.isalpha() for c in text)
    lang, conf = detect(text)
    if letters < MIN_LETTERS:
        # Hệ chữ riêng thì vài chữ cũng đủ biết; chữ Latin ngắn như "ok", "alo" thì không.
        known = lang if conf >= 0.9 and lang in set(SCRIPT_LANG.values()) | {"zh", "vi"} else None
        return LangReport(known, conf if known else 0.0, "short", [], [(p, known) for p in pieces])
    tagged: list[tuple[str, str | None]] = []
    weight: Counter = Counter()
    for p in pieces:
        n = sum(c.isalpha() for c in p)
        got = detect(p)[0] if n >= MIN_PIECE_LETTERS and len(pieces) > 1 else lang
        tagged.append((p, got or lang))
        if got:
            weight[got] += n
    main = weight.most_common(1)[0][0] if weight else lang
    allowed = [set(pair) for pair in mixed_ok]
    mixed = [x for x in weight if x != main and not _siblings(x, main) and {x, main} not in allowed]
    return LangReport(main, conf, "ok" if main else "uncertain", [main, *mixed] if mixed else [], tagged)
