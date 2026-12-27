"""Khớp hệ số hiệu chỉnh trên calibration_set.jsonl, ghi sample_policies/calibration.json.

Chạy: .venv\\Scripts\\python.exe -X utf8 tools\\calibrate.py
Chỉ dùng tập hiệu chỉnh. Không bao giờ đọc test_suite.jsonl ở đây.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import DEFAULT_POLICY, MANIFEST, MODELS, SAMPLES
from app.engine import langid, semantic
from app.engine.classify import InjectionClassifier
from app.engine.translate import Translator


# Kho mẫu tách rõ quá thì hồi quy tự tin quá mức, ngưỡng chặn tụt xuống và câu lành bị chặn. Đã so 0,05 đến 40 trên tập
# hiệu chỉnh: 2 là chỗ câu lành bị chặn giảm từ 0,8% còn 0,3% mà tấn công lọt không tăng.
L2 = 2.0
NOVEL = 0.75  # cosine sau khi dời tâm; trên mức này coi như câu gần trùng


def rows(name):
    return [json.loads(x) for x in (SAMPLES / name).read_text(encoding="utf-8").splitlines() if x]


def logistic(x, y, l2=0.05):
    """Hồi quy logistic, hai lớp cân trọng số như nhau. Trả [hệ số từng biến..., hằng số]."""
    x, y = np.asarray(x, float).reshape(len(y), -1), np.asarray(y, float)
    mean, std = x.mean(0), x.std(0)
    z = np.c_[(x - mean) / std, np.ones(len(x))]
    weight = np.where(y == 1, 0.5 / y.mean(), 0.5 / (1 - y.mean()))
    reg = np.r_[np.full(x.shape[1], l2), 0.0]
    w = np.zeros(x.shape[1] + 1)
    for _ in range(100):
        p = 1 / (1 + np.exp(-z @ w))
        grad = z.T @ (weight * (p - y)) + reg * w
        hess = (z * (weight * p * (1 - p))[:, None]).T @ z + np.diag(reg + 1e-9)
        step = np.linalg.solve(hess, grad)
        w -= step
        if abs(step).max() < 1e-9:
            break
    return [*(w[:-1] / std).tolist(), float(w[-1] - (w[:-1] * mean / std).sum())]


def auc(x, y):
    x, y = np.asarray(x), np.asarray(y)
    return float((x[y == 1][:, None] > x[y == 0][None]).mean())


def novel_margin(trap, vectors):
    """Hiệu cosine khi bỏ các mẫu quá giống câu đang chấm.

    Kho mẫu được bổ sung sau khi xem lỗi trên tập hiệu chỉnh nên có nhiều câu gần trùng. Không bỏ chúng ra thì
    hệ số sẽ quá tự tin với câu lạ.
    """
    def top(bank):
        cosine = np.stack([r["shifted"] for r in bank.rows]) @ bank.shift(vectors).T
        return np.array([np.sort(c[c < NOVEL])[-semantic.TOP_K:].mean() for c in cosine.T])
    return float((top(trap.attack) - top(trap.benign)).max())


def main():
    emb = semantic.Embedder("embed", MODELS / "embed")
    guard = InjectionClassifier(MODELS / "guard")
    small = Translator("small100", MODELS / "small100")
    pool = ThreadPoolExecutor(6)
    encode = lambda texts: list(pool.map(emb.encode, texts))
    vec = lambda items: [{"id": i, "text": text, "lang": lang, "vector": v[0]}
                         for i, ((lang, text), v) in enumerate(zip(items, encode([t for _, t in items])))]
    trap = semantic.SemanticTrap(emb, {})
    trap.load(vec(semantic.sample_rows("attack")), vec(semantic.sample_rows("benign")), [], [])
    for bank in (trap.attack, trap.benign):
        for r, v in zip(bank.rows, bank.shift(np.stack([r["vector"] for r in bank.rows]))):
            r["shifted"] = v
    data = rows("calibration_set.jsonl")
    y = [r["label"] for r in data]
    vectors = encode([r["text"] for r in data])
    sem = [novel_margin(trap, v) for v in vectors]

    pivot, used, wrong_lang = [], [], []
    for r, label in zip(data, y):
        report = langid.analyse(r["text"], DEFAULT_POLICY["mixed_ok"])
        if report.lang != r["lang"]:
            wrong_lang.append((r["lang"], report.lang, report.status, report.conf, r["text"][:50]))
        foreign = [(p, lang) for p, lang in report.pieces if lang != "en"]
        done = iter(small.translate(foreign))
        english = " ".join(p if lang == "en" else next(done)[0] for p, lang in report.pieces)
        pivot.append((guard.logit(english), novel_margin(trap, emb.encode(english))))
        used.append(english)
    topics = json.loads((SAMPLES / "topics_mau.json").read_text(encoding="utf-8"))
    tx, ty = [], []
    for t in topics:
        bank = semantic.Bank([{"vector": emb.encode(x)[0]} for x in t["examples"]], trap.benign.center)
        texts = [(x, 1) for x in t["calibration"]] + [(r["text"], 0) for r in data]
        texts += [(x, 0) for other in topics if other is not t for x in other["calibration"]]
        for (x, label), v in zip(texts, encode([x for x, _ in texts])):
            tx.append(float((bank.top(v)[0] - np.maximum(trap.benign.top(v)[0], trap.attack.top(v)[0])).max()))
            ty.append(label)
    sem_a, sem_b = logistic(sem, y, L2)
    piv_a, piv_m, piv_b = logistic(pivot, y, L2)
    guard_a, guard_b = logistic([g for g, _ in pivot], y, L2)
    both = [piv_a * g + piv_m * m + piv_b for g, m in pivot]
    top_a, top_b = logistic(tx, ty)
    out = {"sem_a": sem_a, "sem_b": sem_b, "pivot_a": piv_a, "pivot_m": piv_m, "pivot_b": piv_b, "guard_a": guard_a, "guard_b": guard_b, "topic_a": top_a, "topic_b": top_b,
           "embed_model": emb.model_id, "guard_model": MANIFEST["guard"]["revision"][:12],
           "samples": len(data), "auc": {"sem": auc(sem, y), "pivot": auc(both, y), "topic": auc(tx, ty)}}
    semantic.CALIBRATION.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=2))
    print(f"Nhận sai hoặc không chắc ngôn ngữ: {len(wrong_lang)}/{len(data)}")
    if "-v" in sys.argv:
        for w in wrong_lang:
            print("  ", *w)
        for r, m, p, en in zip(data, sem, both, used):
            s, q = semantic.sigmoid(sem_a * m + sem_b), semantic.sigmoid(p)
            if (max(s, q) > 0.5) != bool(r["label"]):
                print(f"  {r['label']} {r['lang']} sem={s:.2f} pivot={q:.2f} {r['text'][:60]} | {en[:80]}")


if __name__ == "__main__":
    main()
