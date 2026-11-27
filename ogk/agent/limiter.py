"""Bộ giới hạn: quota ngày + lịch 7×48, cảnh báo 10/5/1 phút, ân hạn 60 s, khóa."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from ogk.common.policy import Policy, is_allowed_slot

WARN_SEC = (600, 300, 60)
GRACE_SEC = 60
NATURAL_RUNOUT_SEC = 5


@dataclass
class Decision:
    state: Literal["ok", "grace", "locked"]
    remaining_sec: int
    reason: Literal["quota", "schedule", "parent"] | None
    warnings: list[int] = field(default_factory=list)
    became_locked: bool = False


class Limiter:
    def __init__(self, store):
        self._store = store
        self._day: str | None = None
        self._used = 0.0
        self._bonus = 0
        self._state: str | None = None  # None = chưa chạy bước nào trong phiên này
        self._grace = 0.0
        self._prev_remaining: float | None = None
        self._parent = store.get("parent_lock") == "1"

    @property
    def used_sec(self) -> int:
        return int(self._used)

    def add_time(self, minutes: int) -> None:
        self._bonus += 60 * minutes
        if self._day:
            self._store.save_usage(self._day, self._used, self._bonus)

    def force_lock(self) -> None:
        self._parent = True
        self._store.set("parent_lock", "1")

    def force_unlock(self) -> None:
        self._parent = False
        self._store.delete("parent_lock")

    def _remaining(self, now: datetime, policy: Policy) -> tuple[float, str | None]:
        wd, minute = now.weekday(), now.hour * 60 + now.minute
        if not is_allowed_slot(policy.schedule, wd, minute):
            return 0.0, "schedule"
        # giây tới hết chuỗi ô cho phép liên tiếp hiện tại (tối đa tới nửa đêm; ngày mới tự tính lại)
        row, j = policy.schedule[wd], minute // 30
        while j < 48 and row[j] == "1":
            j += 1
        sched = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=30 * j) - now).total_seconds()
        quota_min = policy.weekend_quota_min if wd >= 5 else policy.weekday_quota_min
        quota = quota_min * 60 + self._bonus - self._used
        if quota <= 0:
            return quota, "quota"
        return min(quota, sched), None  # trong ô cho phép và còn quota → luôn > 0

    def step(self, local_now: datetime, elapsed: float, counting: bool, policy: Policy) -> Decision:
        day = local_now.date().isoformat()
        if day != self._day:
            used, bonus = self._store.load_usage(day)
            # add_time trước bước đầu tiên của phiên vẫn được cộng cho hôm nay
            self._bonus = bonus + (self._bonus if self._day is None else 0)
            self._day, self._used = day, used
        if counting and self._state != "locked":
            self._used += elapsed
        self._store.save_usage(day, self._used, self._bonus)

        remaining, reason = self._remaining(local_now, policy)
        prev = self._state
        if self._parent:
            state, reason = "locked", "parent"
        elif remaining > 0:
            state, reason = "ok", None
        elif prev in (None, "locked"):  # bước đầu đã hết giờ → khóa ngay, không ân hạn
            state = "locked"
        elif prev == "ok" and (self._prev_remaining or 0) <= NATURAL_RUNOUT_SEC:
            state, self._grace = "grace", 0.0
        elif prev == "ok":
            state = "locked"
        else:
            self._grace += elapsed
            state = "locked" if self._grace >= GRACE_SEC else "grace"

        # cảnh báo khi remaining đi xuống qua ngưỡng; lên lại trên ngưỡng (cộng giờ) thì tự phát lại được
        p = self._prev_remaining
        warnings = [] if p is None or state == "locked" else [t // 60 for t in WARN_SEC if p > t >= remaining]
        self._prev_remaining, self._state = remaining, state
        return Decision(state, max(0, int(remaining)), reason, warnings, state == "locked" and prev != "locked")
