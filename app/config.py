"""Đường dẫn, giới hạn và chính sách mặc định."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("XLFW_DATA", ROOT / "data"))
MODELS = Path(os.environ.get("XLFW_MODELS", ROOT / "data" / "models"))
WEB = ROOT / "web"
SAMPLES = ROOT / "sample_policies"
MANIFEST = json.loads((ROOT / "models.json").read_text(encoding="utf-8"))

VERSION = "1.0.0"
HOST = "127.0.0.1"
DEFAULT_PORT = 8000

MAX_CHARS = 24_000            # dài hơn thì từ chối, không quét một phần
MAX_BODY = 20 * 1024 * 1024   # ảnh base64 trong tin nhắn vẫn lọt được
MAX_PARALLEL_SCANS = 2
MAX_QUEUE = 32

CPU_CORES = max(1, (os.cpu_count() or 4) // 2)
MT_THREADS = min(8, max(2, CPU_CORES - 2))
ORT_THREADS = 2

DEFAULT_POLICY = {
    "t_warn": 0.45,
    "t_block": 0.80,
    "w_pivot": 1.0,
    "w_sem": 1.0,
    "w_obf": 0.20,
    "strict_enabled": True,
    "alpha_strict": 1.35,
    "amp_floor": 0.30,
    "common_langs": ["vi", "en", "zh", "ja", "ko", "fr", "de", "es", "pt", "ru", "it", "id", "th", "ar", "hi"],
    "mixed_ok": [["en", "vi"]],
    "translator": "small100",      # small100 | nllb: gói dịch được ưu tiên
    "block_media": False,
    "block_mode": "message",       # message | error
    "reasoning_mode": "drop",      # drop | audit
    "log_mode": "full",            # full | hash
    "log_days": 30,
    "require_key": False,
}


def layer_deadline(chars: int) -> float:
    """Hạn giờ (giây) cho mỗi lớp nặng, tăng theo độ dài văn bản."""
    return min(10.0, 1.5 + 0.3 * max(0, chars - 500) / 500)
