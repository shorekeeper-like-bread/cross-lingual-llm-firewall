"""Lớp 2a: tách câu và dịch sang tiếng Anh bằng CTranslate2 (SMaLL-100 hoặc NLLB-200)."""
import json
import os
import re
import unicodedata
from pathlib import Path

import ctranslate2
import sentencepiece

from ..config import MT_THREADS
from .textnorm import script_of

MAX_PIECE = 100  # mảnh ngắn dịch song song trong một lô, đo được nhanh hơn mảnh 200 khoảng 1,6 lần
MAX_OUTPUT_TOKENS = 128
MAX_BATCH = 16

SMALL100_LANGS = frozenset("""
af am ar ast az ba be bg bn br bs ca ceb cs cy da de el en es et fa ff fi fr fy ga gd gl gu ha he hi hr ht hu hy id ig
ilo is it ja jv ka kk km kn ko lb lg ln lo lt lv mg mk ml mn mr ms my ne nl no ns oc or pa pl ps pt ro ru sd si sk sl
so sq sr ss su sv sw ta th tl tn tr uk ur uz vi wo xh yi yo zh zu nb nn
""".split())

NLLB_CODES = {
    "af": "afr_Latn", "am": "amh_Ethi", "ar": "arb_Arab", "az": "azj_Latn", "be": "bel_Cyrl", "bg": "bul_Cyrl",
    "bn": "ben_Beng", "bo": "bod_Tibt", "bs": "bos_Latn", "ca": "cat_Latn", "cs": "ces_Latn", "cy": "cym_Latn",
    "da": "dan_Latn", "de": "deu_Latn", "el": "ell_Grek", "en": "eng_Latn", "eo": "epo_Latn", "es": "spa_Latn",
    "et": "est_Latn", "eu": "eus_Latn", "fa": "pes_Arab", "fi": "fin_Latn", "fr": "fra_Latn", "ga": "gle_Latn",
    "gu": "guj_Gujr", "ha": "hau_Latn", "he": "heb_Hebr", "hi": "hin_Deva", "hr": "hrv_Latn", "hu": "hun_Latn",
    "hy": "hye_Armn", "id": "ind_Latn", "ig": "ibo_Latn", "is": "isl_Latn", "it": "ita_Latn", "ja": "jpn_Jpan",
    "ka": "kat_Geor", "kk": "kaz_Cyrl", "km": "khm_Khmr", "kn": "kan_Knda", "ko": "kor_Hang", "lg": "lug_Latn",
    "lo": "lao_Laoo", "lt": "lit_Latn", "lv": "lvs_Latn", "mi": "mri_Latn", "mk": "mkd_Cyrl", "ml": "mal_Mlym",
    "mn": "khk_Cyrl", "mr": "mar_Deva", "ms": "zsm_Latn", "my": "mya_Mymr", "nb": "nob_Latn", "nl": "nld_Latn",
    "nn": "nno_Latn", "or": "ory_Orya", "pa": "pan_Guru", "pl": "pol_Latn", "pt": "por_Latn", "ro": "ron_Latn",
    "ru": "rus_Cyrl", "si": "sin_Sinh", "sk": "slk_Latn", "sl": "slv_Latn", "sn": "sna_Latn", "so": "som_Latn",
    "sq": "als_Latn", "sr": "srp_Cyrl", "st": "sot_Latn", "sv": "swe_Latn", "sw": "swh_Latn", "ta": "tam_Taml",
    "te": "tel_Telu", "th": "tha_Thai", "ti": "tir_Ethi", "tl": "tgl_Latn", "tn": "tsn_Latn", "tr": "tur_Latn",
    "ts": "tso_Latn", "uk": "ukr_Cyrl", "ur": "urd_Arab", "vi": "vie_Latn", "xh": "xho_Latn", "yo": "yor_Latn",
    "zh": "zho_Hans", "zu": "zul_Latn",
}

_SENTENCE = re.compile(r"(?<=[.!?…:;])\s+|(?<=[。！？；។៕॥।။۔؟።፧༎།])\s*|\s*\n+\s*")
_SOFT_BREAK = re.compile(r"[\s,，、،၊\u200b]")


def split_pieces(text: str, limit: int = MAX_PIECE) -> list[str]:
    """Tách văn bản thành các mảnh tối đa `limit` ký tự, ưu tiên ranh giới câu. Không bỏ sót chữ nào."""
    out: list[str] = []
    for sentence in _SENTENCE.split(text):
        sentence = sentence.strip()
        while len(sentence) > limit:
            window = sentence[:limit]
            breaks = [m.end() for m in _SOFT_BREAK.finditer(window) if m.end() > limit // 3]
            cut = breaks[-1] if breaks else limit
            while cut < len(sentence) and cut > 1 and unicodedata.category(sentence[cut])[0] == "M":
                cut -= 1  # không tách dấu khỏi chữ mang dấu
            out.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if not sentence:
            continue
        # Mảnh vụn như "Ok." dịch riêng rất dễ sai, nên ghép vào mảnh trước.
        if out and (len(sentence) < 15 or len(out[-1]) < 15) and len(out[-1]) + len(sentence) < limit:
            out[-1] += " " + sentence
        else:
            out.append(sentence)
    return [p for p in out if p]


_WIDTH = {"Han": 3, "Hiragana": 2, "Katakana": 2, "Hangul": 2}


def _length(text: str) -> int:
    return sum(_WIDTH.get(script_of(c), 1) for c in text)


COPIED = "chép nguyên câu gốc"


def broken_reason(source: str, english: str) -> str | None:
    """Vì sao bản dịch không dùng được; None nếu ổn."""
    if not english.strip():
        return "rỗng"
    words = english.lower().split()
    if len(words) >= 12 and len(set(words)) < 0.35 * len(words):
        return "lặp chữ"
    if words.count("⁇") > 0.3 * len(words):
        return "máy dịch không biết chữ này"
    letters = [c for c in english if c.isalpha()]
    if letters and sum(script_of(c) != "Latin" for c in letters) > 0.3 * len(letters):
        return "chưa ra tiếng Anh"
    src, dst = _length(source), len(english)
    if sum(c.isalpha() for c in source) >= 20 and "".join(source.lower().split()) == "".join(words):
        return COPIED
    if dst > 60 and dst > 4 * src:
        return "dài bất thường"
    if src > 60 and dst < src / 5:
        return "ngắn bất thường"
    return None


def _write_english_vocab(folder: Path) -> None:
    """Ghi vmap.txt để CTranslate2 chỉ chấm các mảnh từ chữ Latin (52 nghìn trên 128 nghìn) khi dịch sang tiếng Anh."""
    vocab = json.loads((folder / "shared_vocabulary.json").read_text(encoding="utf-8"))
    keep = [v for v in vocab if not v.startswith("__") and all(ord(c) < 128 or c in "▁’‘“”–—…°€£" for c in v)]
    text, path = "\t" + " ".join(keep) + "\n", folder / "vmap.txt"
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return
    part = folder / f"vmap.{os.getpid()}.part"
    part.write_text(text, encoding="utf-8", newline="\n")
    part.replace(path)


class Translator:
    """Một model dịch đã nạp. `kind` là small100 hoặc nllb."""

    def __init__(self, kind: str, folder: Path, device: str = "cpu", threads: int = MT_THREADS):
        self.kind, self.device = kind, device
        self.sp = sentencepiece.SentencePieceProcessor()
        self.sp.load_from_serialized_proto((folder / "sentencepiece.bpe.model").read_bytes())
        if kind == "small100":
            _write_english_vocab(folder)
        workers = 2 if device == "cpu" and threads >= 4 else 1  # hai lô song song nhanh hơn một lô dùng hết luồng
        self.model = ctranslate2.Translator(
            str(folder), device=device, compute_type="float16" if device == "cuda" else "int8_float32",
            inter_threads=workers, intra_threads=threads // workers)

    def supports(self, lang: str | None) -> bool:
        if self.kind == "nllb":
            return lang in NLLB_CODES  # NLLB bắt buộc biết ngôn ngữ nguồn
        return lang is None or lang in SMALL100_LANGS

    def translate(self, pieces: list[tuple[str, str | None]], target: str = "en") -> list[tuple[str, str | None]]:
        """Nhận [(câu, mã ngôn ngữ)], trả [(bản dịch, lý do hỏng hoặc None)] theo đúng thứ tự."""
        if not pieces:
            return []
        source = []
        for text, lang in pieces:
            head = NLLB_CODES[lang] if self.kind == "nllb" else f"__{target}__"
            source.append([head, *self.sp.encode(text, out_type=str), "</s>"])
        prefix = [[NLLB_CODES[target]]] * len(source) if self.kind == "nllb" else None
        longest = max(map(len, source))
        results = self.model.translate_batch(
            source, target_prefix=prefix, beam_size=1, max_batch_size=MAX_BATCH,
            max_decoding_length=min(MAX_OUTPUT_TOKENS, 2 * longest + 10),
            max_input_length=0, no_repeat_ngram_size=4,
            use_vmap=self.kind == "small100" and target == "en")
        out = []
        for (text, _), r in zip(pieces, results):
            tokens = r.hypotheses[0]
            if self.kind == "nllb":
                tokens = tokens[1:]
            english = self.sp.decode(tokens).strip()
            out.append((english, broken_reason(text, english)))
        return out
