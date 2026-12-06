"""Local SQLite storage for chats, messages and uploaded documents."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
  id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  role TEXT NOT NULL, content TEXT NOT NULL, meta TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, created);
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  filename TEXT NOT NULL, stored_path TEXT NOT NULL, kind TEXT NOT NULL,
  n_units INTEGER NOT NULL, n_chars INTEGER NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
  doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL, location TEXT NOT NULL, text TEXT NOT NULL,
  PRIMARY KEY (doc_id, idx)
);
"""


def _id() -> str:
    return uuid.uuid4().hex[:16]


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)
        self.db.commit()

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    # chats
    def create_chat(self, title: str = "New chat") -> dict:
        now = time.time()
        cid = _id()
        self._exec("INSERT INTO chats VALUES (?,?,?,?)", (cid, title, now, now))
        return {"id": cid, "title": title, "created": now, "updated": now}

    def list_chats(self) -> list[dict]:
        return self._all("SELECT * FROM chats ORDER BY updated DESC")

    def get_chat(self, cid: str) -> dict | None:
        rows = self._all("SELECT * FROM chats WHERE id=?", (cid,))
        return rows[0] if rows else None

    def rename_chat(self, cid: str, title: str) -> None:
        self._exec("UPDATE chats SET title=? WHERE id=?", (title[:200], cid))

    def touch_chat(self, cid: str) -> None:
        self._exec("UPDATE chats SET updated=? WHERE id=?", (time.time(), cid))

    def delete_chat(self, cid: str) -> list[str]:
        paths = [d["stored_path"] for d in self.list_documents(cid)]
        self._exec("DELETE FROM chats WHERE id=?", (cid,))
        return paths

    # messages
    def add_message(self, cid: str, role: str, content: str, meta: dict | None = None) -> dict:
        mid = _id()
        now = time.time()
        self._exec("INSERT INTO messages VALUES (?,?,?,?,?,?)",
                   (mid, cid, role, content, json.dumps(meta or {}, ensure_ascii=False), now))
        self.touch_chat(cid)
        return {"id": mid, "chat_id": cid, "role": role, "content": content, "meta": meta or {}, "created": now}

    def update_message(self, mid: str, content: str, meta: dict) -> None:
        self._exec("UPDATE messages SET content=?, meta=? WHERE id=?", (content, json.dumps(meta, ensure_ascii=False), mid))

    def list_messages(self, cid: str) -> list[dict]:
        rows = self._all("SELECT * FROM messages WHERE chat_id=? ORDER BY created, rowid", (cid,))
        for r in rows:
            r["meta"] = json.loads(r["meta"])
        return rows

    def delete_message(self, mid: str) -> None:
        self._exec("DELETE FROM messages WHERE id=?", (mid,))

    # documents
    def add_document(self, cid: str, filename: str, stored_path: str, kind: str, chunks: list[tuple[str, str]], n_units: int) -> dict:
        did = _id()
        now = time.time()
        n_chars = sum(len(t) for _, t in chunks)
        with self._lock:
            self.db.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?,?)",
                            (did, cid, filename, stored_path, kind, n_units, n_chars, now))
            self.db.executemany("INSERT INTO chunks VALUES (?,?,?,?)",
                                [(did, i, loc, txt) for i, (loc, txt) in enumerate(chunks)])
            self.db.commit()
        self.touch_chat(cid)
        return {"id": did, "chat_id": cid, "filename": filename, "kind": kind, "n_units": n_units, "n_chars": n_chars, "created": now}

    def list_documents(self, cid: str) -> list[dict]:
        return self._all("SELECT * FROM documents WHERE chat_id=? ORDER BY created", (cid,))

    def get_document(self, did: str) -> dict | None:
        rows = self._all("SELECT * FROM documents WHERE id=?", (did,))
        return rows[0] if rows else None

    def delete_document(self, did: str) -> None:
        self._exec("DELETE FROM documents WHERE id=?", (did,))

    def chat_chunks(self, cid: str) -> list[dict]:
        return self._all(
            "SELECT c.doc_id, c.idx, c.location, c.text, d.filename FROM chunks c "
            "JOIN documents d ON d.id=c.doc_id WHERE d.chat_id=? ORDER BY d.created, c.idx", (cid,))
