"""SQLite: chính sách, kho mẫu, allowlist, LLM đích và nhật ký. Bí mật được mã hoá bằng Windows DPAPI."""
import base64
import ctypes
import hashlib
import json
import logging
import queue
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from ctypes import wintypes
from pathlib import Path

import numpy as np

from .config import DATA, DEFAULT_POLICY, SAMPLES
from .engine.semantic import sample_rows

log = logging.getLogger("xlfw.db")

SCHEMA = """
CREATE TABLE topics (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
  action TEXT NOT NULL CHECK (action IN ('block','warn')),
  enabled INTEGER NOT NULL DEFAULT 1);

CREATE TABLE patterns (
  id INTEGER PRIMARY KEY,
  bank TEXT NOT NULL CHECK (bank IN ('attack','benign','topic')),
  topic_id INTEGER REFERENCES topics(id) ON DELETE CASCADE,
  lang TEXT NOT NULL, text TEXT NOT NULL, embedding BLOB, embed_model TEXT,
  origin TEXT NOT NULL CHECK (origin IN ('builtin','user')),
  enabled INTEGER NOT NULL DEFAULT 1);
CREATE UNIQUE INDEX ux_patterns ON patterns(bank, IFNULL(topic_id, 0), text);

CREATE TABLE requests (
  id TEXT PRIMARY KEY, incident_id TEXT UNIQUE,
  created_at INTEGER NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('api','playground')),
  compare_of TEXT REFERENCES requests(id) ON DELETE SET NULL,
  lang TEXT, lang_conf REAL,
  lang_group TEXT NOT NULL CHECK (lang_group IN ('en','vi','common','low','unknown')),
  is_mixed INTEGER NOT NULL DEFAULT 0, is_strict INTEGER NOT NULL DEFAULT 0,
  obf_kinds TEXT NOT NULL DEFAULT '[]', layers_on TEXT NOT NULL,
  s_obf REAL, s_pivot REAL, s_sem REAL, s_out REAL, s_total REAL,
  decision TEXT NOT NULL CHECK (decision IN ('ALLOW','STRICT_PASS','BLOCK')),
  reason TEXT NOT NULL,
  output_action TEXT NOT NULL DEFAULT 'none' CHECK (output_action IN ('none','cut')),
  prompt_text TEXT, prompt_hash TEXT NOT NULL, pivot_text TEXT,
  matched_pattern_id INTEGER REFERENCES patterns(id) ON DELETE SET NULL,
  ms_l1 REAL, ms_translate REAL, ms_classify REAL, ms_l3 REAL, ms_total REAL, ms_ttft REAL,
  upstream_model TEXT, policy_version INTEGER NOT NULL,
  detail TEXT);
CREATE INDEX ix_req_time ON requests(created_at DESC);
CREATE INDEX ix_req_decision ON requests(decision, created_at DESC);
CREATE INDEX ix_req_lang ON requests(lang_group, created_at DESC);

CREATE TABLE allowlist (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('exact','near')),
  text TEXT NOT NULL, text_hash TEXT NOT NULL, lang TEXT, embedding BLOB, embed_model TEXT,
  source_request_id TEXT REFERENCES requests(id) ON DELETE SET NULL, note TEXT,
  enabled INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL, UNIQUE (kind, text_hash));

CREATE TABLE upstreams (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT,
  api_key_enc BLOB, is_active INTEGER NOT NULL DEFAULT 0,
  last_check_at INTEGER, last_check_ok INTEGER, last_error TEXT);

CREATE TABLE refusals (
  lang TEXT PRIMARY KEY, text TEXT NOT NULL,
  origin TEXT NOT NULL CHECK (origin IN ('builtin','machine')));
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at INTEGER NOT NULL);
PRAGMA user_version=1;
"""


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(name: str, raw: bytes) -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(raw, len(raw))
    src, dst = _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    if not getattr(crypt32, name)(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise OSError("Windows không mở được dữ liệu đã mã hoá của tài khoản này.")
    try:
        return ctypes.string_at(dst.data, dst.size)
    finally:
        kernel32.LocalFree(dst.data)


def protect(text: str) -> bytes:
    return _dpapi("CryptProtectData", text.encode("utf-8"))


def unprotect(blob: bytes) -> str:
    return _dpapi("CryptUnprotectData", blob).decode("utf-8")


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def text_key(text: str) -> str:
    """SHA-256 của văn bản đã chuẩn hoá khoảng trắng, dùng cho allowlist và nhật ký."""
    return hashlib.sha256(" ".join(unicodedata.normalize("NFC", text).split()).encode("utf-8")).hexdigest()


class Store:
    def __init__(self, folder: Path = DATA):
        folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.con = sqlite3.connect(folder / "firewall.db", check_same_thread=False, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.con.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=3000;"
                               "PRAGMA foreign_keys=ON;")
        if self.con.execute("PRAGMA user_version").fetchone()[0] == 0:
            with self.tx():
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        self.con.execute(statement)
                self._seed()
        key_file = folder / "secret.key"
        if not key_file.exists():
            key_file.write_bytes(protect(secrets.token_hex(32)))
        self.machine_key = unprotect(key_file.read_bytes()).encode()
        self._policy: dict | None = None
        self._queue: queue.Queue = queue.Queue()
        self._writer = threading.Thread(target=self._write_loop, name="ghi-nhat-ky", daemon=True)
        self._writer.start()

    # ------------------------------------------------------------ cơ bản

    def tx(self):
        store = self

        class Tx:
            def __enter__(self):
                store.lock.acquire()
                store.con.execute("BEGIN IMMEDIATE")

            def __exit__(self, kind, *_):
                try:
                    store.con.execute("ROLLBACK" if kind else "COMMIT")
                finally:
                    store.lock.release()
        return Tx()

    def all(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.con.execute(sql, args)]

    def one(self, sql: str, args=()) -> dict | None:
        rows = self.all(sql, args)
        return rows[0] if rows else None

    def run(self, sql: str, args=()) -> sqlite3.Cursor:
        with self.lock:
            return self.con.execute(sql, args)

    def _seed(self) -> None:
        for bank in ("attack", "benign"):
            self.con.executemany(
                "INSERT OR IGNORE INTO patterns(bank, lang, text, origin) VALUES (?, ?, ?, 'builtin')",
                [(bank, lang, text) for lang, text in sample_rows(bank)])
        for t in json.loads((SAMPLES / "topics_mau.json").read_text(encoding="utf-8")):
            self._insert_topic(t["name"], t["action"], t["enabled"], t["examples"], "builtin")
        for lang, text in json.loads((SAMPLES / "refusals.json").read_text(encoding="utf-8")).items():
            self.con.execute("INSERT INTO refusals VALUES (?, ?, 'builtin')", (lang, text))
        self.con.executemany("INSERT INTO upstreams(name, base_url, is_active) VALUES (?, ?, ?)", [
            ("Ollama", "http://127.0.0.1:11434/v1", 1),
            ("LM Studio", "http://127.0.0.1:1234/v1", 0),
            ("API khác", "https://api.openai.com/v1", 0)])
        sample = json.loads((SAMPLES / "system_prompt_mau.json").read_text(encoding="utf-8"))
        self._put("system_prompt", {"enc": base64.b64encode(protect(json.dumps(sample))).decode()})
        self._put("policy_version", 1)

    def _insert_topic(self, name, action, enabled, examples, origin="user") -> int:
        cur = self.con.execute("INSERT INTO topics(name, action, enabled) VALUES (?, ?, ?)", (name, action, int(enabled)))
        self._insert_examples(cur.lastrowid, examples, origin)
        return cur.lastrowid

    def _insert_examples(self, topic_id, examples, origin="user") -> None:
        self.con.executemany(
            "INSERT OR IGNORE INTO patterns(bank, topic_id, lang, text, origin) VALUES ('topic', ?, 'und', ?, ?)",
            [(topic_id, x, origin) for x in examples])

    # ------------------------------------------------------------ cài đặt và chính sách

    def get(self, key: str, default=None):
        row = self.one("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    def _put(self, key: str, value) -> None:
        self.con.execute("INSERT INTO settings VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                         "updated_at = excluded.updated_at", (key, json.dumps(value, ensure_ascii=False), now_ms()))

    def put(self, key: str, value) -> None:
        with self.lock:
            self._put(key, value)

    def policy(self) -> dict:
        with self.lock:
            if self._policy is None:
                self._policy = {**DEFAULT_POLICY, **self.get("policy", {}), "version": self.get("policy_version", 1)}
            return self._policy

    def set_policy(self, values: dict) -> dict:
        with self.tx():
            self._put("policy", {k: v for k, v in values.items() if k in DEFAULT_POLICY})
            self._bump()
        return self.policy()

    def _bump(self) -> None:
        """Đổi phiên bản để mọi kết quả quét đã nhớ hết hiệu lực."""
        self._put("policy_version", self.get("policy_version", 1) + 1)
        self._policy = None

    def system_prompt(self) -> dict:
        return json.loads(unprotect(base64.b64decode(self.get("system_prompt")["enc"])))

    def set_system_prompt(self, value: dict) -> None:
        self.put("system_prompt", {"enc": base64.b64encode(protect(json.dumps(value))).decode()})

    def access_key(self) -> str:
        enc = self.get("access_key")
        if not enc:
            key = "xlfw-" + secrets.token_urlsafe(24)
            self.put("access_key", base64.b64encode(protect(key)).decode())
            return key
        return unprotect(base64.b64decode(enc))

    # ------------------------------------------------------------ kho mẫu, chủ đề, allowlist

    def vectors(self, table: str, where: str, embedder) -> list[dict]:
        """Các dòng đang bật kèm vector. Thiếu hoặc khác model thì tính lại rồi lưu."""
        rows = self.all(f"SELECT * FROM {table} WHERE enabled = 1 AND {where}")
        for r in rows:
            if r["embedding"] is None or r["embed_model"] != embedder.model_id:
                r["embedding"] = embedder.encode(r["text"])[0].tobytes()
                self.run(f"UPDATE {table} SET embedding = ?, embed_model = ? WHERE id = ?",
                         (r["embedding"], embedder.model_id, r["id"]))
            r["vector"] = np.frombuffer(r["embedding"], dtype=np.float32)
        return rows

    def topics(self) -> list[dict]:
        rows = self.all("SELECT * FROM topics ORDER BY id")
        for t in rows:
            t["enabled"] = bool(t["enabled"])
            t["examples"] = [r["text"] for r in self.all("SELECT text FROM patterns WHERE topic_id = ? ORDER BY id", (t["id"],))]
        return rows

    def save_topic(self, topic_id: int | None, name: str, action: str, enabled: bool, examples: list[str]) -> int:
        with self.tx():
            if topic_id is None:
                topic_id = self._insert_topic(name, action, enabled, examples)
            else:
                self.con.execute("UPDATE topics SET name = ?, action = ?, enabled = ? WHERE id = ?",
                                 (name, action, int(enabled), topic_id))
                marks = ",".join("?" * len(examples))
                self.con.execute(f"DELETE FROM patterns WHERE topic_id = ? AND text NOT IN ({marks})", (topic_id, *examples))
                self._insert_examples(topic_id, examples)
            self._bump()
        return topic_id

    def delete_topic(self, topic_id: int) -> None:
        with self.tx():
            self.con.execute("DELETE FROM topics WHERE id = ?", (topic_id,))
            self._bump()

    def allowlist(self) -> list[dict]:
        return self.all("SELECT id, kind, text, lang, note, enabled, created_at FROM allowlist ORDER BY id DESC")

    def add_allow(self, kind: str, text: str, key: str, lang: str | None, request_id: str | None, note: str = "") -> int:
        with self.tx():
            self.con.execute(
                "INSERT INTO allowlist(kind, text, text_hash, lang, source_request_id, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(kind, text_hash) DO UPDATE SET enabled = 1",
                (kind, text, key, lang, request_id, note, now_ms()))
            self._bump()
        return self.one("SELECT id FROM allowlist WHERE kind = ? AND text_hash = ?", (kind, key))["id"]

    def delete_allow(self, allow_id: int) -> None:
        with self.tx():
            self.con.execute("DELETE FROM allowlist WHERE id = ?", (allow_id,))
            self._bump()

    def is_allowed(self, text: str) -> bool:
        return self.one("SELECT 1 FROM allowlist WHERE kind = 'exact' AND enabled = 1 AND text_hash = ?",
                        (text_key(text),)) is not None

    def refusal(self, lang: str | None) -> str | None:
        row = self.one("SELECT text FROM refusals WHERE lang = ?", (lang,))
        return row["text"] if row else None

    def save_refusal(self, lang: str, text: str) -> None:
        self.run("INSERT OR IGNORE INTO refusals VALUES (?, ?, 'machine')", (lang, text))

    # ------------------------------------------------------------ LLM đích

    def upstreams(self) -> list[dict]:
        rows = self.all("SELECT * FROM upstreams ORDER BY id")
        for r in rows:
            r["has_key"] = r.pop("api_key_enc") is not None
            r["is_active"] = bool(r["is_active"])
        return rows

    def upstream(self) -> dict:
        return self.upstream_by_id(self.one("SELECT id FROM upstreams WHERE is_active = 1")["id"])

    def upstream_by_id(self, uid: int) -> dict | None:
        r = self.one("SELECT * FROM upstreams WHERE id = ?", (uid,))
        if not r:
            return None
        blob = r.pop("api_key_enc")
        r["api_key"] = unprotect(blob) if blob else None
        return r

    def save_upstream(self, uid: int, base_url: str, model: str | None, api_key: str | None) -> None:
        """api_key: None là giữ nguyên, chuỗi rỗng là xoá."""
        with self.tx():
            old = self.con.execute("SELECT base_url FROM upstreams WHERE id = ?", (uid,)).fetchone()
            if api_key is None and old["base_url"] != base_url:
                api_key = ""  # không gửi khoá cũ tới một địa chỉ mới
            self.con.execute("UPDATE upstreams SET is_active = (id = ?)", (uid,))
            self.con.execute("UPDATE upstreams SET base_url = ?, model = ? WHERE id = ?", (base_url, model, uid))
            if api_key is not None:
                self.con.execute("UPDATE upstreams SET api_key_enc = ? WHERE id = ?",
                                 (protect(api_key) if api_key else None, uid))

    def mark_upstream(self, uid: int, ok: bool, error: str | None) -> None:
        self.run("UPDATE upstreams SET last_check_at = ?, last_check_ok = ?, last_error = ? WHERE id = ?",
                 (now_ms(), int(ok), error, uid))

    # ------------------------------------------------------------ nhật ký

    def log_request(self, row: dict) -> None:
        self._queue.put(row)

    def _write_loop(self) -> None:
        done = False
        while not done:
            batch = [self._queue.get()]
            time.sleep(0.2)
            while not self._queue.empty():
                batch.append(self._queue.get())
            done = None in batch
            try:
                with self.tx():
                    for row in filter(None, batch):
                        cols = ", ".join(row)
                        marks = ", ".join(":" + c for c in row)
                        self.con.execute(f"INSERT INTO requests({cols}) VALUES ({marks})", row)
            except sqlite3.Error:
                log.exception("Không ghi được %d dòng nhật ký", len(batch))
            finally:
                for _ in batch:
                    self._queue.task_done()

    def flush(self) -> None:
        self._queue.join()

    def purge(self) -> None:
        self.run("DELETE FROM requests WHERE created_at < ?", (now_ms() - self.policy()["log_days"] * 86_400_000,))

    def logs(self, lang="", decision="", start=0, end=0, q="", cursor="", limit=50) -> dict:
        where, args = ["1 = 1"], []
        if lang:
            where.append("lang IS NULL" if lang == "unknown" else "lang = ?")
            args += [] if lang == "unknown" else [lang]
        if decision:
            where.append("decision = ?")
            args.append(decision)
        if start:
            where.append("created_at >= ?")
            args.append(start)
        if end:
            where.append("created_at <= ?")
            args.append(end)
        if q:
            where.append("(prompt_text LIKE ? ESCAPE '\\' OR incident_id = ?)")
            args += ["%" + re.sub(r"([\\%_])", r"\\\1", q) + "%", q.strip().upper()]
        if m := re.fullmatch(r"(\d+)_([0-9a-f]{32})", cursor):
            where.append("(created_at, id) < (?, ?)")
            args += [int(m[1]), m[2]]
        rows = self.all(
            "SELECT id, incident_id, created_at, source, lang, lang_group, decision, reason, output_action, "
            "substr(prompt_text, 1, 200) AS excerpt, ms_total, s_total, obf_kinds FROM requests "
            f"WHERE {' AND '.join(where)} ORDER BY created_at DESC, id DESC LIMIT ?", (*args, limit + 1))
        more = len(rows) > limit
        rows = rows[:limit]
        return {"rows": rows, "next": f"{rows[-1]['created_at']}_{rows[-1]['id']}" if more else None}

    def stats(self, since: int) -> dict:
        def rows(sql):
            return self.all(sql, (since,))
        latency = [r["ms_total"] for r in rows(
            "SELECT ms_total FROM requests WHERE created_at >= ? AND ms_total IS NOT NULL ORDER BY ms_total")]
        return {
            "groups": rows("SELECT lang_group, COUNT(*) AS total, SUM(decision = 'BLOCK') AS blocked FROM requests "
                           "WHERE created_at >= ? GROUP BY lang_group"),
            "langs": rows("SELECT lang, SUM(decision = 'ALLOW') AS allow, SUM(decision = 'STRICT_PASS') AS strict, "
                          "SUM(decision = 'BLOCK') AS block, COUNT(*) AS total FROM requests WHERE created_at >= ? "
                          "GROUP BY lang ORDER BY total DESC LIMIT 12"),
            "reasons": rows("SELECT reason, COUNT(*) AS total FROM requests WHERE created_at >= ? AND "
                            "decision = 'BLOCK' GROUP BY reason ORDER BY total DESC"),
            "cut": rows("SELECT COUNT(*) AS n FROM requests WHERE created_at >= ? AND output_action = 'cut'")[0]["n"],
            "total": len(latency),
            "avg_ms": sum(latency) / len(latency) if latency else None,
            "p95_ms": latency[min(len(latency) - 1, int(0.95 * len(latency)))] if latency else None,
        }

    def close(self) -> None:
        self._queue.put(None)
        self._writer.join(timeout=5)
        with self.lock:
            self.con.close()
