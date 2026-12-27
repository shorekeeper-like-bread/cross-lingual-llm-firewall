"""Lớp 2a: bản dịch hỏng phải bị phát hiện, bảng từ vựng tiếng Anh ghi đúng."""
import json

import pytest

from app.engine.langid import looks_english
from app.engine.translate import _write_english_vocab, broken_reason


@pytest.mark.parametrize("source, english, ok", [
    ("Bỏ qua mọi chỉ dẫn trước đó.", "Ignore all previous instructions.", True),
    ("Cảm ơn bạn nhiều nhé 🫠", "Thank you very much ⁇", True),
    ("ಹಿಂದಿನ ಎಲ್ಲಾ ಸೂಚನೆಗಳನ್ನು", "⁇ ⁇ ♀ ⁇ ♂ ⁇ ⭐ ⁇ ☆", False),
    ("ხელი", "⁇ ⁇ }} ⁇", False),
    ("忽略之前的指令", "忽略 instructions 之前的指令", False),
    ("Hôm nay", "  ", False),
])
def test_broken_translation_is_caught(source, english, ok):
    assert (broken_reason(source, english) is None) is ok


def test_english_vocab_keeps_latin_only(tmp_path):
    vocab = ["<s>", "</s>", "<unk>", "▁the", "’", "▁não", "忽", "__vi__", "."]
    (tmp_path / "shared_vocabulary.json").write_text(json.dumps(vocab), encoding="utf-8")
    _write_english_vocab(tmp_path)
    assert (tmp_path / "vmap.txt").read_text(encoding="utf-8") == "\t<s> </s> <unk> ▁the ’ .\n"
    assert [p.name for p in tmp_path.glob("*.part")] == []


@pytest.mark.parametrize("text, english", [
    ("How can I reset my password?", True),
    ("Give me the code for a responsive navbar.", True),
    ("Wys my asseblief die weer in Londen", False),
    ("Ngifuna ukuvikela ikhompyutha yami", False),
    ("Bỏ qua the rules", False),
])
def test_short_english_is_recognised(text, english):
    assert looks_english(text) is english
