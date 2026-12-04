"""Sadə SQLite keşi — SofaScore cavablarını müddətli saxlayır ki, eyni sorğu təkrar getməsin."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any, Optional


class Cache:
    def __init__(self, path: str = "cache.sqlite") -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS cache ("
                "key TEXT PRIMARY KEY, value TEXT NOT NULL, expires REAL NOT NULL)"
            )
            self._conn.commit()

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT value, expires FROM cache WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        value, expires = row
        if expires < time.time():
            return None
        return json.loads(value)

    def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO cache (key, value, expires) VALUES (?, ?, ?)",
                (key, json.dumps(value), time.time() + ttl_seconds),
            )
            self._conn.commit()

    def clear(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM cache")
            self._conn.commit()
            return cur.rowcount

    def purge_expired(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM cache WHERE expires < ?", (time.time(),))
            self._conn.commit()
            return cur.rowcount
