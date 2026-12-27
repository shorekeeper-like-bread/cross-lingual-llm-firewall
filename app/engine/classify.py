"""Lớp 2b: Prompt Guard 2 chấm ý định ghi đè chỉ dẫn trên văn bản tiếng Anh."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from ..config import ORT_THREADS

# Cửa sổ nhỏ vừa nhanh hơn 510 token, vừa không làm loãng một câu lệnh nằm giữa đoạn dài.
WINDOW = 126
OVERLAP = 32

# Chạy song song các đoạn của một văn bản dài. Việc đưa vào đây không được tự gọi lại FAN, kẻo chờ nhau mãi.
FAN = ThreadPoolExecutor(6, thread_name_prefix="doan")


def onnx_session(path: Path, threads: int = ORT_THREADS) -> ort.InferenceSession:
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    # Luồng chờ kiểu quay vòng chiếm trọn nhân CPU và làm Ollama chậm đi.
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


def windows(ids: list[int], size: int, overlap: int) -> list[list[int]]:
    if len(ids) <= size:
        return [ids]
    step = size - overlap
    return [ids[i:i + size] for i in range(0, len(ids) - overlap, step)]


class InjectionClassifier:
    def __init__(self, folder: Path):
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.session = onnx_session(folder / "model.quant.onnx")
        self.inputs = {i.name for i in self.session.get_inputs()}
        self.cls = self.tokenizer.token_to_id("[CLS]")
        self.sep = self.tokenizer.token_to_id("[SEP]")

    def logit(self, text: str) -> float:
        """Độ nghiêng về "có ý ghi đè" (hiệu hai logit), lấy cao nhất trên mọi cửa sổ."""
        ids = self.tokenizer.encode(text, add_special_tokens=False).ids
        # Mỗi lượt một cửa sổ: model lượng tử hoá động cho kết quả lệch nếu ghép lô có đệm.
        return max(FAN.map(self._window, windows(ids, WINDOW, OVERLAP)))

    def _window(self, part: list[int]) -> float:
        row = np.array([[self.cls, *part, self.sep]], dtype=np.int64)
        feed = {"input_ids": row, "attention_mask": np.ones_like(row), "token_type_ids": np.zeros_like(row)}
        out = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0][0]
        return float(out[1] - out[0])
