"""Vòng lặp agent: mỗi giây đếm giờ + áp chính sách; luồng phụ đồng bộ server mỗi 60 s."""
import logging
import queue
import threading
import time
from collections.abc import Callable
from zoneinfo import ZoneInfo

import httpx
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from ogk.agent.clock import TrustedClock
from ogk.agent.config import AgentSettings
from ogk.agent.limiter import Decision, Limiter
from ogk.agent.policy_cache import PolicyCache
from ogk.agent.store import LocalStore
from ogk.agent.sync import DeviceRevoked, ServerClient, Syncer

log = logging.getLogger("ogk.agent")

IDLE_LIMIT_SEC = 300
RELOCK_EVERY_SEC = 3
MAX_TICK_SEC = 5
SYNC_EVERY_SEC = 60


class Agent:
    def __init__(self, store: LocalStore, cache: PolicyCache, clock: TrustedClock, limiter: Limiter,
                 syncer: Syncer | None, *, tz: ZoneInfo, is_locked: Callable[[], bool],
                 idle_seconds: Callable[[], float | None], lock: Callable[[], None], mono=time.monotonic):
        self.store, self.cache, self.clock, self.limiter, self.syncer = store, cache, clock, limiter, syncer
        self.tz, self._is_locked, self._idle, self._lock, self._mono = tz, is_locked, idle_seconds, lock, mono
        self._last = mono()
        self._last_lock = float("-inf")
        self.commands: queue.Queue[dict] = queue.Queue()
        self.decision: Decision | None = None

    def _event(self, type_: str, subject: str, duration: int = 0, policy_id: int | None = None) -> None:
        self.store.add_event(type_, subject, self.clock.now(), duration, policy_id)

    def apply(self, commands: list[dict]) -> None:
        for c in commands:
            if c["kind"] == "add_time":
                self.limiter.add_time(c["arg"])
                self._event("override_granted", "parent", duration=c["arg"] * 60)
            elif c["kind"] == "lock":
                self.limiter.force_lock()
            elif c["kind"] == "unlock":
                self.limiter.force_unlock()

    def tick(self) -> Decision:
        m = self._mono()
        elapsed, self._last = m - self._last, m
        if elapsed > MAX_TICK_SEC:  # máy ngủ/ngủ đông: GetTickCount64 vẫn chạy, không tính là thời gian dùng
            elapsed = 0.0
        drift = self.clock.check()
        if drift is not None:
            self._event("clock_tamper", "system_clock", duration=int(abs(drift)))
        while not self.commands.empty():
            self.apply([self.commands.get_nowait()])

        policy = self.cache.effective(self.clock.now())
        session_locked = self._is_locked()
        # ponytail: idle None (service ở session 0) coi như đang dùng; tray báo idle thật ở kế hoạch 4
        counting = not session_locked and (self._idle() or 0) < IDLE_LIMIT_SEC
        d = self.limiter.step(self.clock.local(self.tz), elapsed, counting, policy)

        for minutes in d.warnings:
            self._event("quota_warning", f"quota_{minutes}m", policy_id=policy.version)
        if d.became_locked:
            self._event("locked", d.reason or "quota", policy_id=policy.version)
        if d.state == "locked" and not session_locked and m - self._last_lock >= RELOCK_EVERY_SEC:
            self._lock()
            self._last_lock = m
        self.decision = d
        return d

    def sync(self) -> None:
        status = "locked" if self.decision and self.decision.state == "locked" else "active"
        for c in self.syncer.sync_once(status, self.limiter.used_sec):
            self.commands.put(c)

    def run_forever(self, stop: threading.Event) -> None:
        def sync_loop():
            while not stop.is_set():
                try:
                    self.sync()
                except DeviceRevoked:
                    log.warning("Thiết bị đã bị phụ huynh gỡ khỏi tài khoản — agent dừng.")
                    stop.set()
                except Exception:
                    log.exception("Đồng bộ lỗi")
                stop.wait(SYNC_EVERY_SEC)

        threading.Thread(target=sync_loop, name="ogk-sync", daemon=True).start()
        while not stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("tick lỗi")
            stop.wait(1)


def open_store(settings: AgentSettings) -> LocalStore:
    return LocalStore(settings.data / "agent.db")


def server_client(settings: AgentSettings, store: LocalStore) -> ServerClient:
    return ServerClient(httpx.Client(base_url=settings.server_url, timeout=10), store)


def build_agent(settings: AgentSettings, lock: Callable[[], None] | None = None) -> Agent:
    """Dựng Agent thật trên Windows. Cần đã ghép đôi (store có device_id, child_id)."""
    from ogk.agent import winsys

    store = open_store(settings)
    if store.get("child_id") is None:
        raise RuntimeError("Chưa ghép đôi: chạy `python -m ogk.agent enroll` trước")
    clock = TrustedClock(store)
    cache = PolicyCache(store, load_pem_public_key(settings.pubkey.read_bytes()), int(store.get("child_id")))
    syncer = Syncer(server_client(settings, store), store, cache, clock)
    return Agent(store, cache, clock, Limiter(store), syncer, tz=ZoneInfo(settings.tz),
                 is_locked=winsys.session_locked, idle_seconds=winsys.user_idle_seconds,
                 lock=lock or winsys.lock_workstation)
