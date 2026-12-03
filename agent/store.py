"""Cola local cifrada (SQLite + Fernet/AES) para resiliencia offline (sección 2.2).

Cada registro se guarda cifrado; sólo se borra cuando el servidor confirma la
recepción. La llave vive en el perfil del usuario y, en Windows, se protege con
DPAPI cuando pywin32 está disponible.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time

from cryptography.fernet import Fernet


def _protect(data: bytes) -> bytes:
    if sys.platform.startswith("win"):
        try:
            import win32crypt  # type: ignore
            return b"DPAPI" + win32crypt.CryptProtectData(data, "tt", None, None, None, 0)
        except Exception:
            pass
    return data


def _unprotect(data: bytes) -> bytes:
    if data.startswith(b"DPAPI"):
        import win32crypt  # type: ignore
        return win32crypt.CryptUnprotectData(data[5:], None, None, None, 0)[1]
    return data


def load_key(path: str) -> bytes:
    if os.path.exists(path):
        with open(path, "rb") as f:
            return _unprotect(f.read())
    key = Fernet.generate_key()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(_protect(key))
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key


class EncryptedQueue:
    def __init__(self, db_path: str, key_path: str):
        self.f = Fernet(load_key(key_path))
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.execute("""CREATE TABLE IF NOT EXISTS queue (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload BLOB NOT NULL, created REAL NOT NULL)""")
        self.conn.commit()

    def put(self, kind: str, item: dict) -> None:
        blob = self.f.encrypt(json.dumps(item, ensure_ascii=False).encode())
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO queue(id, kind, payload, created) VALUES (?,?,?,?)",
                              (item["id"], kind, blob, time.time()))
            self.conn.commit()

    def get(self, item_id: str) -> dict | None:
        with self.lock:
            r = self.conn.execute("SELECT payload FROM queue WHERE id=?", (item_id,)).fetchone()
        return json.loads(self.f.decrypt(r[0])) if r else None

    def peek(self, kind: str, limit: int = 200) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT payload FROM queue WHERE kind=? ORDER BY created LIMIT ?",
                                     (kind, limit)).fetchall()
        return [json.loads(self.f.decrypt(r[0])) for r in rows]

    def ack(self, ids: list[str]) -> None:
        with self.lock:
            self.conn.executemany("DELETE FROM queue WHERE id=?", [(i,) for i in ids])
            self.conn.commit()

    def count(self) -> int:
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM queue").fetchone()[0]
