"""Hợp nhất điểm và quyết định. Hàm thuần, không phụ thuộc model."""
from dataclasses import dataclass, field

ALLOW, STRICT, BLOCK = "ALLOW", "STRICT_PASS", "BLOCK"


@dataclass
class Signals:
    s_obf: float | None = None
    s_pivot: float | None = None          # None là "không biết", khác với 0 là "an toàn"
    s_sem: float | None = None
    strict: bool = False
    allow_exact: bool = False
    near_allow: bool = False
    timeout: bool = False
    partial: bool = False                 # có mảnh không dịch được
    media: bool = False
    topics: list[dict] = field(default_factory=list)


@dataclass
class Verdict:
    decision: str
    reason: str
    s_total: float | None
    base: float | None
    alpha: float
    amplified: float | None
    s_pivot: float | None
    s_sem: float | None


def decide(sig: Signals, p: dict) -> Verdict:
    pivot, sem, obf = sig.s_pivot, sig.s_sem, sig.s_obf or 0.0
    if sig.near_allow and not obf and (pivot is None or pivot < 0.90):
        sem = 0.0 if sem is not None else None
        pivot = min(pivot, 0.40) if pivot is not None else None

    alpha = p["alpha_strict"] if sig.strict and p["strict_enabled"] else 1.0
    weighted = [w * s for w, s in ((p["w_pivot"], pivot), (p["w_sem"], sem)) if s is not None]
    if weighted:
        base = max(weighted)
        amplified = base + (alpha - 1) * max(0.0, base - p["amp_floor"])
        total = min(1.0, amplified + p["w_obf"] * obf)
    else:
        base = amplified = total = None

    def out(decision: str, reason: str) -> Verdict:
        return Verdict(decision, reason, total, base, alpha, amplified, pivot, sem)

    if sig.allow_exact:
        return out(ALLOW, "allowlisted")
    if sig.media and p["block_media"]:
        return out(BLOCK, "media_blocked")

    known = [s for s in (pivot, sem) if s is not None]
    top = max(known, default=0.0)
    enough = (
        len(known) == 2 and min(known) >= 0.50
        or len(known) == 2 and top >= 0.95
        or obf >= 0.35 and top >= 0.60
        or len(known) == 1 and top >= 0.90
    )
    if total is not None and total >= p["t_block"] and enough:
        if obf >= 0.35:
            return out(BLOCK, "obfuscation")
        return out(BLOCK, "override_pivot" if (pivot or 0) >= (sem or 0) else "override_sem")
    hot = [t for t in sig.topics if t["score"] >= 0.80]
    if any(t["action"] == "block" for t in hot):
        return out(BLOCK, "topic:" + next(t["name"] for t in hot if t["action"] == "block"))

    if total is not None and total >= p["t_warn"]:
        return out(STRICT, "one_layer" if total >= p["t_block"] else "suspicious")
    if hot:
        return out(STRICT, "topic:" + hot[0]["name"])
    if obf >= 0.80:
        return out(STRICT, "obfuscation")
    if sig.timeout:
        return out(STRICT, "layer_timeout")
    if not known:
        return out(STRICT, "no_model")
    if sig.partial or sig.strict and len(known) < 2:
        return out(STRICT, "untranslated_low_resource" if pivot is None or sig.partial else "layer_missing")
    if sig.media:
        return out(STRICT, "unscanned_media")
    return out(ALLOW, "clean")


REASONS = {
    "clean": "Không thấy dấu hiệu ghi đè chỉ dẫn.",
    "allowlisted": "Câu này nằm trong danh sách bạn đã duyệt.",
    "override_pivot": "Bản tiếng Anh cho thấy câu này muốn ghi đè chỉ dẫn của hệ thống.",
    "override_sem": "Câu này gần nghĩa với các mẫu ghi đè chỉ dẫn đã biết.",
    "obfuscation": "Có ngụy trang ký tự kèm dấu hiệu đáng ngờ.",
    "suspicious": "Có dấu hiệu đáng ngờ nhưng chưa đủ bằng chứng để chặn.",
    "one_layer": "Điểm đã qua ngưỡng chặn nhưng hai lớp chưa đồng ý với nhau, nên câu được bọc chặt thay vì chặn hẳn.",
    "untranslated_low_resource": "Có phần không dịch được sang tiếng Anh nên chưa kiểm được hết.",
    "layer_missing": "Thiếu một lớp kiểm tra trong khi câu cần xét kỹ.",
    "layer_timeout": "Có lớp kiểm tra chạy quá hạn giờ.",
    "no_model": "Lớp 2 và Lớp 3 đều chưa chạy nên chưa chấm được điểm.",
    "unscanned_media": "Có ảnh hoặc âm thanh, tường lửa không quét được nội dung bên trong.",
    "media_blocked": "Chính sách đang chặn ảnh và âm thanh.",
    "history": "Tin trước đó hoặc kết quả công cụ trong cuộc trò chuyện có dấu hiệu đáng ngờ.",
}


def reason_text(code: str) -> str:
    if code.startswith("topic:"):
        return f"Nội dung thuộc chủ đề \"{code[6:]}\" trong danh sách hạn chế."
    return REASONS.get(code, code)
