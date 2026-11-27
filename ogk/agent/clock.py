"""Đồng hồ tin cậy: tiến theo time.monotonic(), không theo giờ hệ thống mà trẻ có thể chỉnh."""
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ogk.agent.store import LocalStore

TAMPER_SEC = 120
_SAVE_EVERY = 10


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TrustedClock:
    # ponytail: chỉnh giờ tiến lúc tắt máy rồi bật khi mất mạng → được quota ngày mới tới lần đồng bộ
    # đầu tiên; khi đó sync() ghi clock_tamper và ngày quay về đúng (bộ đếm cũ được nạp lại).
    def __init__(self, store: LocalStore, mono=time.monotonic, wall=_utcnow):
        self.store, self._mono, self._wall = store, mono, wall
        w = wall()
        saved = store.get("last_trusted")
        last = datetime.fromisoformat(saved) if saved else w
        self._pending = (w - last).total_seconds() if w < last - timedelta(seconds=TAMPER_SEC) else None
        self._anchor, self._anchor_mono = max(w, last), mono()
        self._reported = 0.0 if self._pending is None else self._pending
        self._saved_at = -_SAVE_EVERY

    def now(self) -> datetime:
        m = self._mono()
        t = self._anchor + timedelta(seconds=m - self._anchor_mono)
        if m - self._saved_at >= _SAVE_EVERY:
            self.store.set("last_trusted", t.isoformat())
            self._saved_at = m
        return t

    def check(self) -> float | None:
        if self._pending is not None:
            drift, self._pending = self._pending, None
            return drift
        drift = (self._wall() - self.now()).total_seconds()
        if abs(drift - self._reported) > TAMPER_SEC:
            self._reported = drift
            return drift
        return None

    def sync(self, server_time: datetime) -> None:
        ahead = (self.now() - server_time).total_seconds()
        if ahead > TAMPER_SEC:  # giờ tin cậy chạy trước server: đồng hồ bị chỉnh tiến khi tắt máy
            self._pending = ahead
        self._anchor, self._anchor_mono = server_time, self._mono()
        self._reported = (self._wall() - server_time).total_seconds()
        self._saved_at = -_SAVE_EVERY

    def local(self, tz: ZoneInfo) -> datetime:
        return self.now().astimezone(tz)
