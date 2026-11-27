"""Kho cục bộ của agent: bản sao chính sách, token, bộ đếm theo ngày, hàng đợi sự kiện."""
import base64
import sqlite3
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ogk.common.policy import safe_subject

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usage (day TEXT PRIMARY KEY, used_sec REAL NOT NULL, bonus_sec INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY, ts TEXT NOT NULL, type TEXT NOT NULL, subject TEXT NOT NULL,
    duration_sec INTEGER NOT NULL, policy_id INTEGER
);
"""
_SECRET_KEYS = {"access_token", "refresh_token"}
_CRYPTPROTECT_UI_FORBIDDEN, _CRYPTPROTECT_LOCAL_MACHINE = 0x1, 0x4


def _protect(value: str) -> str:
    """Bọc token bằng DPAPI phạm vi máy (dịch vụ SYSTEM và agent console cùng đọc được)."""
    if sys.platform != "win32":
        return value
    import win32crypt
    blob = win32crypt.CryptProtectData(value.encode(), None, None, None, None,
                                       _CRYPTPROTECT_LOCAL_MACHINE | _CRYPTPROTECT_UI_FORBIDDEN)
    return "dpapi:" + base64.b64encode(blob).decode()


def _unprotect(value: str) -> str:
    if not value.startswith("dpapi:"):
        return value  # giá trị cũ chưa mã hóa
    import win32crypt
    return win32crypt.CryptUnprotectData(base64.b64decode(value[6:]), None, None, None,
                                         _CRYPTPROTECT_UI_FORBIDDEN)[1].decode()


class LocalStore:
    def __init__(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()  # vòng tick và luồng sync dùng chung kết nối
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    def _q(self, sql: str, args=()) -> list[tuple]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def get(self, key: str) -> str | None:
        rows = self._q("SELECT value FROM kv WHERE key=?", (key,))
        if not rows:
            return None
        return _unprotect(rows[0][0]) if key in _SECRET_KEYS else rows[0][0]

    def set(self, key: str, value: str) -> None:
        if key in _SECRET_KEYS:
            value = _protect(value)
        self._q("INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))

    def delete(self, key: str) -> None:
        self._q("DELETE FROM kv WHERE key=?", (key,))

    def kv_prefix(self, prefix: str) -> dict[str, str]:
        """Trả về tất cả cặp key/value có khóa bắt đầu bằng prefix."""
        rows = self._q("SELECT key, value FROM kv WHERE substr(key, 1, ?) = ?", (len(prefix), prefix))
        return {k: v for k, v in rows}

    def load_usage(self, day: str) -> tuple[float, int]:
        rows = self._q("SELECT used_sec, bonus_sec FROM usage WHERE day=?", (day,))
        return (float(rows[0][0]), int(rows[0][1])) if rows else (0.0, 0)

    def save_usage(self, day: str, used_sec: float, bonus_sec: int) -> None:
        self._q("INSERT INTO usage VALUES(?, ?, ?) ON CONFLICT(day) DO UPDATE "
                "SET used_sec=excluded.used_sec, bonus_sec=excluded.bonus_sec", (day, used_sec, bonus_sec))

    def add_event(self, type: str, subject: str, ts: datetime, duration_sec: int = 0,
                  policy_id: int | None = None) -> str:
        eid = str(uuid.uuid4())
        self._q("INSERT INTO events VALUES(?, ?, ?, ?, ?, ?)",
                (eid, ts.astimezone(timezone.utc).isoformat(), type, safe_subject(subject), duration_sec, policy_id))
        return eid

    def pending_events(self, limit: int = 500) -> list[dict]:
        rows = self._q("SELECT event_id, ts, type, subject, duration_sec, policy_id FROM events "
                       "ORDER BY ts LIMIT ?", (limit,))
        keys = ("event_id", "ts", "type", "subject", "duration_sec", "policy_id")
        return [dict(zip(keys, r)) for r in rows]

    def ack_events(self, ids: list[str]) -> None:
        if ids:
            self._q(f"DELETE FROM events WHERE event_id IN ({','.join('?' * len(ids))})", ids)

    def wipe(self, keep_day: str | None = None) -> None:
        """Xóa dữ liệu sử dụng của trẻ (giữ token ghép đôi).

        keep_day: giữ bộ đếm quota/nhóm của ngày này — đó là dữ liệu áp luật, xóa sẽ cho trẻ thêm giờ.
        """
        self._q("DELETE FROM usage WHERE ? IS NULL OR day < ?", (keep_day, keep_day))
        self._q("DELETE FROM events")
        self._q("DELETE FROM kv WHERE key LIKE 'cat:%' AND (? IS NULL OR substr(key, 5, 10) < ?)",
                (keep_day, keep_day))
