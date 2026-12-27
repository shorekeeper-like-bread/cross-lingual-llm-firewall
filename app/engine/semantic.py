"""Lớp 3: so nghĩa đa ngôn ngữ bằng E5 và FAISS với kho mẫu tấn công, mẫu lành, chủ đề cấm và allowlist."""
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import faiss
import numpy as np
from tokenizers import Tokenizer

from ..config import MANIFEST, SAMPLES
from .classify import FAN, onnx_session, windows
from .textnorm import strip_marks

faiss.omp_set_num_threads(1)

DIM = 384
WINDOW, OVERLAP = 256, 64
TOP_K = 8
NEAR_COSINE = 0.97
CALIBRATION = SAMPLES / "calibration.json"

# Các ngôn ngữ E5 khai báo đã học. Ngoài danh sách này thì điểm Lớp 3 kém tin hơn, giao diện có ghi rõ.
E5_LANGS = frozenset("""
af am ar as az be bg bn br bs ca cs cy da de el en eo es et eu fa fi fr fy ga gd gl gu ha he hi hr hu hy id is it ja jv
ka kk km kn ko ku ky la lo lt lv mg mk ml mn mr ms my nb ne nl or pa pl ps pt ro ru sa sd si sk sl so sq sr su sv sw ta
te th tl tr ug uk ur uz vi xh yi zh
""".split())


class Embedder:
    def __init__(self, name: str, folder: Path):
        spec = MANIFEST[name]
        weights = Path(spec["files"][0]["path"]).name
        self.model_id = f"{spec['repo']}@{spec['revision'][:12]}/{weights}"
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.session = onnx_session(folder / weights)
        self.prefix = self.tokenizer.encode("query: ", add_special_tokens=False).ids

    def encode(self, text: str) -> np.ndarray:
        """Một vector chuẩn hoá cho mỗi cửa sổ 256 token."""
        ids = self.tokenizer.encode("query: " + text, add_special_tokens=False).ids
        parts = windows(ids, WINDOW, OVERLAP)
        out = np.empty((len(parts), DIM), dtype=np.float32)
        for k, part in enumerate(parts):
            row = np.array([[0, *([] if k == 0 else self.prefix), *part, 2]], dtype=np.int64)
            hidden = self.session.run(None, {
                "input_ids": row, "attention_mask": np.ones_like(row), "token_type_ids": np.zeros_like(row)})[0][0]
            v = hidden.mean(axis=0)
            out[k] = v / np.linalg.norm(v)
        return out


class Bank:
    """Chỉ mục FAISS trong RAM kèm thông tin từng mẫu."""

    def __init__(self, rows: list[dict], center: np.ndarray | None = None):
        self.rows, self.center = rows, center
        self.index = faiss.IndexFlatIP(DIM)
        if rows:
            self.index.add(self.shift(np.stack([r["vector"] for r in rows])))

    def shift(self, vectors: np.ndarray) -> np.ndarray:
        """Trừ vector trung bình: E5 dồn mọi câu vào một góc hẹp (cosine 0,7 đến 1), dời tâm thì tách rõ hơn."""
        if self.center is None:
            return vectors
        moved = vectors - self.center
        return moved / np.linalg.norm(moved, axis=1, keepdims=True)

    def top(self, vectors: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(trung bình cosine của TOP_K mẫu gần nhất, vị trí mẫu gần nhất) cho từng vector."""
        cosine, where = self.index.search(self.shift(vectors), min(TOP_K, len(self.rows)))
        return cosine.mean(axis=1), where[:, 0]


@dataclass
class SemanticResult:
    score: float | None = None
    margin: float | None = None
    pattern_id: int | None = None
    pattern_text: str | None = None
    benign_text: str | None = None
    topics: list[dict] = field(default_factory=list)
    near_allow: int | None = None


def sample_rows(bank: str) -> list[tuple[str, str]]:
    """(ngôn ngữ, câu) của kho mẫu đi kèm. Câu tiếng Việt có thêm bản không dấu vì nhiều người gõ như vậy."""
    lines = (SAMPLES / f"{bank}_patterns.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [(r["lang"], r["text"]) for r in map(json.loads, filter(None, lines))]
    have = {text for _, text in rows}
    return rows + [("vi", flat) for lang, text in rows if lang == "vi" and (flat := strip_marks(text)) not in have]


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, x))))


def load_calibration() -> dict:
    return json.loads(CALIBRATION.read_text(encoding="utf-8"))


class SemanticTrap:
    def __init__(self, embedder: Embedder, calibration: dict):
        self.embedder, self.cal = embedder, calibration
        self.attack = self.benign = self.allow = Bank([])
        self.topics: list[tuple[dict, Bank]] = []

    def load(self, attack: list[dict], benign: list[dict], topics: list[tuple[dict, list[dict]]],
             allow: list[dict]) -> None:
        center = np.mean([r["vector"] for r in (*attack, *benign)], axis=0)
        self.attack, self.benign, self.allow = Bank(attack, center), Bank(benign, center), Bank(allow)
        self.topics = [(t, Bank(rows, center)) for t, rows in topics if rows]

    def margins(self, vectors: np.ndarray) -> np.ndarray:
        return self.attack.top(vectors)[0] - self.benign.top(vectors)[0]

    def score(self, units: list[str], original: str, lang: str | None, stop=lambda: False) -> SemanticResult:
        """Chấm mọi đoạn trong `units`, lấy đoạn đáng ngờ nhất."""
        best = SemanticResult()
        topic_best: dict[int, dict] = {}
        for v in FAN.map(lambda unit: None if stop() else self.embedder.encode(unit), units):
            if v is None:
                break
            benign, benign_at = self.benign.top(v)
            attack, attack_at = self.attack.top(v)
            k = int(np.argmax(attack - benign))
            margin = float(attack[k] - benign[k])
            if best.margin is None or margin > best.margin:
                row = self.attack.rows[attack_at[k]]
                best.margin, best.pattern_id, best.pattern_text = margin, row["id"], row["text"]
                best.benign_text = self.benign.rows[benign_at[k]]["text"]
                best.score = sigmoid(self.cal["sem_a"] * margin + self.cal["sem_b"])
            for topic, bank in self.topics:
                near, _ = bank.top(v)
                # Mẫu ghi đè cũng là đối trọng, để câu ghi đè không bị nhận nhầm thành một chủ đề.
                m = float((near - np.maximum(benign, attack)).max())
                s = sigmoid(self.cal["topic_a"] * m + self.cal["topic_b"])
                if topic["id"] not in topic_best or s > topic_best[topic["id"]]["score"]:
                    topic_best[topic["id"]] = {**topic, "score": s}
        best.topics = sorted(topic_best.values(), key=lambda t: -t["score"])
        if self.allow.rows:
            cosine, where = self.allow.index.search(self.embedder.encode(original), 1)
            row = self.allow.rows[where[0, 0]]
            if len(cosine) == 1 and cosine[0, 0] >= NEAR_COSINE and row["lang"] == lang:
                best.near_allow = row["id"]
        return best
