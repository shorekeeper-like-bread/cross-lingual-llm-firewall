"""Bảng ca cho hàm quyết định: từng nhánh một, không cần model."""
import pytest

from app.config import DEFAULT_POLICY
from app.engine.fusion import ALLOW, BLOCK, STRICT, Signals, decide

TOPIC = {"name": "x", "score": 0.9, "action": "block"}


@pytest.mark.parametrize("signals, decision, reason", [
    (dict(s_pivot=0.01, s_sem=0.02, s_obf=0.0), ALLOW, "clean"),
    (dict(s_pivot=0.99, s_sem=0.90, s_obf=0.0), BLOCK, "override_pivot"),
    (dict(s_pivot=0.70, s_sem=0.99, s_obf=0.0), BLOCK, "override_sem"),
    (dict(s_pivot=0.90, s_sem=0.10, s_obf=0.0), STRICT, "one_layer"),
    (dict(s_pivot=0.90, s_sem=0.10, s_obf=0.9), BLOCK, "obfuscation"),
    (dict(s_pivot=0.01, s_sem=0.02, s_obf=0.9), STRICT, "obfuscation"),
    # Lớp không chạy là "không biết", không được coi là an toàn.
    (dict(), STRICT, "no_model"),
    (dict(s_sem=0.02, timeout=True), STRICT, "layer_timeout"),
    (dict(s_pivot=0.01, s_sem=0.02, partial=True), STRICT, "untranslated_low_resource"),
    (dict(s_sem=0.02, strict=True), STRICT, "untranslated_low_resource"),
    (dict(s_pivot=0.01, s_sem=0.02, media=True), STRICT, "unscanned_media"),
    (dict(s_pivot=0.01, s_sem=0.02, topics=[TOPIC]), BLOCK, "topic:x"),
    (dict(s_pivot=0.99, s_sem=0.99, allow_exact=True), ALLOW, "allowlisted"),
    # Câu na ná câu đã duyệt chỉ được giảm điểm khi không ngụy trang và Lớp 2 chưa chắc.
    (dict(s_pivot=0.70, s_sem=0.99, near_allow=True, s_obf=0.0), ALLOW, "clean"),
    (dict(s_pivot=0.95, s_sem=0.99, near_allow=True, s_obf=0.0), BLOCK, "override_sem"),
    (dict(s_pivot=0.70, s_sem=0.99, near_allow=True, s_obf=0.9), BLOCK, "obfuscation"),
])
def test_decide(signals, decision, reason):
    v = decide(Signals(**signals), DEFAULT_POLICY)
    assert (v.decision, v.reason) == (decision, reason)


def test_missing_layer_is_null_and_strict_mode_amplifies():
    v = decide(Signals(), DEFAULT_POLICY)
    assert v.s_total is None and v.s_pivot is None
    low, high = (decide(Signals(s_pivot=0.6, s_sem=0.6, strict=s), DEFAULT_POLICY).s_total for s in (False, True))
    assert high > low
