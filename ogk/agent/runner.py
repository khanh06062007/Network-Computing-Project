"""Vòng lặp agent: mỗi giây đếm giờ + áp chính sách; luồng phụ đồng bộ server mỗi 60 s."""
from __future__ import annotations

import json
import logging
import queue
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from ogk.agent import netconfig
from ogk.agent.appcontrol import AppController, AppDecision
from ogk.agent.budgets import CategoryBudgets
from ogk.agent.clock import TrustedClock
from ogk.agent.config import AgentSettings
from ogk.agent.dnsfilter import CategoryDB, DomainDecision, decide_domain, registered_domain
from ogk.agent.dnsproxy import DnsProxy
from ogk.agent.ipc import IpcState
from ogk.agent.limiter import Decision, Limiter
from ogk.agent.policy_cache import PolicyCache
from ogk.agent.store import LocalStore
from ogk.agent.sync import DeviceRevoked, ServerClient, Syncer
from ogk.agent.tls import check_pin, make_ssl_context, pin_at_handshake, response_cert
from ogk.agent.wsclient import WsCommandClient, to_ws_url

log = logging.getLogger("ogk.agent")

IDLE_LIMIT_SEC = 300
RELOCK_EVERY_SEC = 3
MAX_TICK_SEC = 5
SYNC_EVERY_SEC = 60
FIRST_SYNC_WAIT_SEC = 10
_MAX_SEEN_COMMANDS = 500
_THROTTLE_MAX = 512


def _prune(d: dict[str, float], m: float) -> None:
    """Giữ dict throttle gọn: khi quá lớn thì bỏ mục cũ hơn 1 giờ."""
    if len(d) > _THROTTLE_MAX:
        for k in [k for k, ts in d.items() if m - ts > 3600.0]:
            del d[k]


class Agent:
    def __init__(
        self,
        store: LocalStore,
        cache: PolicyCache,
        clock: TrustedClock,
        limiter: Limiter,
        syncer: Syncer | None,
        *,
        tz: ZoneInfo,
        is_locked: Callable[[], bool],
        idle_seconds: Callable[[], float | None],
        lock: Callable[[], None],
        mono=time.monotonic,
        ipc: IpcState | None = None,
        apps: AppController | None = None,
        budgets: CategoryBudgets | None = None,
        cats: CategoryDB | None = None,
        child_name: str = "",
        parent_email: str = "",
        watchdog_launch: Callable[[], int | None] | None = None,
        app_scan_interval: float = 2.0,
    ):
        self.store, self.cache, self.clock, self.limiter, self.syncer = store, cache, clock, limiter, syncer
        self.tz, self._is_locked, self._idle, self._lock, self._mono = tz, is_locked, idle_seconds, lock, mono
        self.ipc = ipc
        self.apps = apps
        self.budgets = budgets
        self.cats = cats
        self.child_name = child_name
        self.parent_email = parent_email
        self._watchdog_launch = watchdog_launch
        self._app_scan_interval = app_scan_interval

        self._last = mono()
        self._last_lock = float("-inf")
        self._last_app_scan = float("-inf")
        self._active_app_cats: set[str] = set()
        self._prev_decision_state: str | None = None

        self.commands: queue.Queue[dict] = queue.Queue()
        self.decision: Decision | None = None
        self.exhausted: set[str] = set()
        self.paused: bool = False

        self._seen_cmd_ids: OrderedDict[int, None] = OrderedDict()
        self._watchdog_fails = 0
        self._watchdog_last_launch = float("-inf")
        self._watchdog_pending = False

        self._dns_lock = threading.Lock()
        self._recent_domain_cats: dict[str, float] = {}
        self._domain_log_at: dict[str, float] = {}
        self._domain_block_at: dict[str, float] = {}
        self._known_requests: dict[int, str] = {}
        self._last_spoof_event = float("-inf")

        if self.ipc is not None:
            self.ipc.status_provider = self._ipc_status
            self.ipc.report_provider = self._ipc_report
            self.ipc.audit_provider = self._ipc_audit
            self.ipc.on_spoof = self._on_ipc_spoof

    def _on_ipc_spoof(self) -> None:
        """Heartbeat IPC không đến từ tray của agent: ghi sự kiện, tối đa 1 lần/10 phút."""
        m = self._mono()
        if m - self._last_spoof_event >= 600.0:
            self._last_spoof_event = m
            log.warning("Heartbeat IPC từ tiến trình lạ — bỏ qua.")
            self._event("unlock_request", "ipc_spoof")

    def _refresh_identity(self) -> None:
        """Lấy tên trẻ + email phụ huynh từ GET /devices/me (cũng làm mới token cho WebSocket)."""
        me = self.syncer.client.request("GET", "/devices/me").raise_for_status().json()
        for key in ("child_name", "parent_email"):
            val = str(me.get(key) or "")
            if val and val != getattr(self, key):
                setattr(self, key, val)
                self.store.set(key, val)

    def _rule_by(self) -> str:
        return f"Bố/mẹ ({self.parent_email})" if self.parent_email else "Bố/mẹ"

    def _event(self, type_: str, subject: str, duration: int = 0, policy_id: int | None = None) -> None:
        self.store.add_event(type_, subject, self.clock.now(), duration, policy_id)

    def _is_online(self) -> bool:
        last = self.store.get("last_sync")
        if not last:
            return False
        try:
            return (self.clock.now() - datetime.fromisoformat(last)).total_seconds() <= 120.0
        except ValueError:
            return False

    def _ipc_status(self) -> dict:
        d = self.decision
        return {
            "state": "ok" if self.paused else (d.state if d else "ok"),
            "remaining_sec": d.remaining_sec if d else 0,
            "reason": None if self.paused else (d.reason if d else None),
            "used_sec": self.limiter.used_sec,
            "policy_version": self.cache.version,
            "online": self._is_online(),
            "child_name": self.child_name,
        }

    def _ipc_report(self) -> dict:
        if self.syncer is None:
            return {"offline": True}
        try:
            return self.syncer.client.request("GET", "/device/report", params={"days": 1}).raise_for_status().json()
        except Exception:
            return {"offline": True}

    def _ipc_audit(self) -> list[dict]:
        if self.syncer is None:
            return []
        try:
            return self.syncer.client.request("GET", "/device/audit").raise_for_status().json()
        except Exception:
            return []

    def notify_app_block(self, name: str, decision: AppDecision) -> None:
        """Gửi thông báo giải thích lên tray khi chặn một ứng dụng."""
        if self.ipc is None:
            return
        if decision.reason == "category_budget":
            msg = f"Đã hết thời gian cho phép của nhóm {decision.category} hôm nay."
        elif decision.reason == "category":
            msg = f"Ứng dụng thuộc nhóm {decision.category} đang bị chặn."
        else:
            msg = "Ứng dụng này bị chặn theo quy định của bố/mẹ."
        can_req = decision.category != "inappropriate"
        self.ipc.push_notice(
            "blocked_app",
            f"Đã chặn {name}",
            msg,
            subject=name,
            rule_by=self._rule_by(),
            can_request=can_req,
        )

    def decide_dns(self, name: str) -> DomainDecision:
        """Quyết định DNS cho một tên miền; khi agent tạm dừng thì luôn cho qua."""
        if self.paused:
            return DomainDecision("allow", "safe", None, None)
        cats = self.cats if self.cats is not None else CategoryDB()
        return decide_domain(name, self.cache.effective(self.clock.now()), cats, set(self.exhausted))

    def on_dns_query(self, name: str, decision: DomainDecision) -> None:
        """Ghi nhận truy vấn DNS, cập nhật nhóm hoạt động và báo tray khi chặn."""
        norm = name.strip().rstrip(".").lower()
        if not norm:
            return
        m = self._mono()
        reg = registered_domain(norm) or norm
        emit_query = False
        emit_block = False
        with self._dns_lock:
            _prune(self._domain_log_at, m)
            _prune(self._domain_block_at, m)
            if m - self._domain_log_at.get(reg, float("-inf")) >= 600.0:
                self._domain_log_at[reg] = m
                emit_query = True
            if decision.action != "block" and decision.category:
                self._recent_domain_cats[decision.category] = m
            if decision.action == "block":
                if m - self._domain_block_at.get(reg, float("-inf")) >= 60.0:
                    self._domain_block_at[reg] = m
                    emit_block = True

        ver = self.cache.version
        if emit_query:
            self._event("domain_query", reg, policy_id=ver)
        if emit_block:
            self._event("blocked_domain", reg, policy_id=ver)
            if self.ipc is not None:
                if decision.reason == "doh":
                    msg = "Kết nối DNS mã hóa (DoH) bị tắt để áp dụng bộ lọc an toàn."
                elif decision.reason == "category_budget":
                    msg = f"Đã hết thời gian cho phép của nhóm {decision.category} hôm nay."
                elif decision.reason == "category":
                    msg = f"Trang web thuộc nhóm {decision.category} đang bị chặn."
                else:
                    msg = "Trang web này bị chặn theo quy định của bố/mẹ."
                can_req = decision.reason != "doh" and decision.category != "inappropriate"
                self.ipc.push_notice(
                    "blocked_domain",
                    f"Đã chặn {reg}",
                    msg,
                    subject=reg,
                    rule_by=self._rule_by(),
                    can_request=can_req,
                )

    def apply(self, commands: list[dict]) -> None:
        for c in commands:
            cid = c.get("id")
            if cid is not None:
                if cid in self._seen_cmd_ids:
                    continue
                self._seen_cmd_ids[cid] = None
                if len(self._seen_cmd_ids) > _MAX_SEEN_COMMANDS:
                    self._seen_cmd_ids.popitem(last=False)

            kind = c.get("kind")
            if kind == "add_time":
                self.limiter.add_time(c["arg"])
                self._event("override_granted", "parent", duration=c["arg"] * 60)
            elif kind == "lock":
                self.limiter.force_lock()
            elif kind == "unlock":
                self.limiter.force_unlock()
            elif kind == "wipe":
                # chỉ xóa dữ liệu báo cáo; bộ đếm quota/nhóm hôm nay là dữ liệu áp luật nên giữ lại
                self.store.wipe(keep_day=self.clock.local(self.tz).date().isoformat())

    def _update_watchdog(self, m: float, session_locked: bool) -> None:
        if session_locked or self.ipc is None or self._watchdog_launch is None:
            return
        if m - self.ipc.last_tray_seen <= 60.0:
            if self.paused:
                log.info("Biểu tượng khay đã quay lại — tiếp tục áp luật.")
            self._watchdog_fails = 0
            self._watchdog_pending = False
            self.paused = False
            return
        if m - self._watchdog_last_launch < 60.0:
            return
        if self._watchdog_pending:  # lần khởi chạy trước thành công mà tray vẫn không xuất hiện
            self._watchdog_fails += 1
            if self._watchdog_fails >= 3 and not self.paused:
                self.paused = True
                log.warning("Không thấy biểu tượng khay sau 3 lần khởi chạy — tạm dừng áp luật.")
                self._event("unlock_request", "tray_watchdog_paused")
        # vẫn khởi chạy lại mỗi 60 s khi đang tạm dừng, để tự tiếp tục khi tray sống lại
        pid = self._watchdog_launch()
        self._watchdog_last_launch = m
        self._watchdog_pending = bool(pid)
        if pid:
            self.ipc.set_tray(int(pid))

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

        now = self.clock.now()
        policy = self.cache.effective(now)
        local_now = self.clock.local(self.tz)
        day = local_now.date().isoformat()
        session_locked = self._is_locked()

        self._update_watchdog(m, session_locked)

        if self.ipc is not None and m - self.ipc.last_tray_seen <= 15.0 and self.ipc.idle_sec is not None:
            idle_val = self.ipc.idle_sec
        else:
            idle_val = self._idle()

        counting = not self.paused and not session_locked and (idle_val or 0) < IDLE_LIMIT_SEC
        d = self.limiter.step(local_now, elapsed, counting, policy)

        if not self.paused and self.apps is not None and m - self._last_app_scan >= self._app_scan_interval:
            self._last_app_scan = m
            self._active_app_cats = self.apps.scan()

        with self._dns_lock:
            self._recent_domain_cats = {
                cat: ts for cat, ts in self._recent_domain_cats.items() if m - ts <= 60.0
            }
            recent_cats = set(self._recent_domain_cats)
        active_cats = set(self._active_app_cats) | recent_cats

        if self.budgets is not None:
            self.budgets.step(day, elapsed, counting, active_cats)
            self.exhausted = self.budgets.exhausted(policy, day)

        if not self.paused:
            for minutes in d.warnings:
                self._event("quota_warning", f"quota_{minutes}m", policy_id=policy.version)
                if self.ipc is not None:
                    self.ipc.push_notice(
                        "warning",
                        "Sắp hết giờ sử dụng",
                        f"Còn {minutes} phút nữa sẽ hết giờ dùng máy.",
                        subject=f"quota_{minutes}m",
                        rule_by=self._rule_by(),
                    )
            if d.state == "grace" and self._prev_decision_state != "grace" and self.ipc is not None:
                self.ipc.push_notice(
                    "grace",
                    "Sắp khóa máy",
                    "Còn 60 giây để lưu bài",
                    subject="grace",
                    rule_by=self._rule_by(),
                )
        # NT1: tạm dừng vẫn giữ khóa của phụ huynh và lịch; quota/app/DNS bỏ qua vì trẻ không thấy lý do
        enforce_lock = not self.paused or d.reason in ("parent", "schedule")
        if enforce_lock:
            if d.became_locked:
                self._event("locked", d.reason or "quota", policy_id=policy.version)
                if self.ipc is not None:
                    reason_msg = {
                        "quota": "Đã hết thời gian sử dụng hôm nay.",
                        "schedule": "Hiện đang ngoài khung giờ được phép dùng máy.",
                        "parent": "Bố/mẹ đã tạm khóa máy.",
                    }.get(d.reason or "quota", "Đã đến lúc nghỉ ngơi.")
                    self.ipc.push_notice(
                        "locked",
                        "Máy sắp bị khóa",
                        reason_msg,
                        subject=d.reason or "quota",
                        rule_by=self._rule_by(),
                        can_request=(d.reason != "parent"),
                    )
            if d.state == "locked" and not session_locked and m - self._last_lock >= RELOCK_EVERY_SEC:
                self._lock()
                self._last_lock = m

        self._prev_decision_state = d.state
        self.decision = d
        return d

    def _sync_requests(self) -> None:
        if self.ipc is None or self.syncer is None:
            return
        while not self.ipc.requests.empty():
            try:
                req_item = self.ipc.requests.get_nowait()
            except queue.Empty:
                break
            try:
                resp = self.syncer.client.request("POST", "/device/requests", json=req_item)
                if 400 <= resp.status_code < 500 and resp.status_code not in (401, 429):
                    log.warning("Yêu cầu không hợp lệ bị từ chối (%s)", resp.status_code)
                    continue
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, dict) and "id" in data:
                    self._known_requests[int(data["id"])] = "pending"
            except DeviceRevoked:
                raise
            except Exception:
                try:
                    self.ipc.requests.put_nowait(req_item)
                except queue.Full:
                    pass
                return

        try:
            rows = self.syncer.client.request("GET", "/device/requests").raise_for_status().json()
        except DeviceRevoked:
            raise
        except Exception:
            return

        if not isinstance(rows, list):
            return
        for row in rows:
            rid = row.get("id")
            status_str = row.get("status")
            if rid is None or status_str is None:
                continue
            prev = self._known_requests.get(rid)
            self._known_requests[rid] = status_str
            if prev == "pending" and status_str in ("approved", "denied"):
                verb = "đồng ý" if status_str == "approved" else "từ chối"
                subj = str(row.get("subject") or "")
                kind = row.get("kind")
                base = "Yêu cầu xin thêm giờ" if kind == "more_time" else f"Yêu cầu mở chặn {subj}"
                note = str(row.get("response") or "").strip()
                msg = f"{base} đã được {verb}." + (f" Lời nhắn: {note}" if note else "")
                self.ipc.push_notice(
                    "request_answered",
                    "Phụ huynh đã trả lời yêu cầu",
                    msg,
                    subject=subj,
                    rule_by=self._rule_by(),
                )
        # chỉ yêu cầu còn pending mới cần theo dõi chuyển trạng thái → dict không phình mãi
        self._known_requests = {k: v for k, v in self._known_requests.items() if v == "pending"}

    def sync(self) -> None:
        if self.paused:
            status = "paused"
        else:
            status = "locked" if self.decision and self.decision.state == "locked" else "active"
        for c in self.syncer.sync_once(status, self.limiter.used_sec):
            self.commands.put(c)
        try:
            self._refresh_identity()
        except DeviceRevoked:
            raise
        except Exception:
            log.debug("Không lấy được /devices/me", exc_info=True)
        self._sync_requests()

    def run_forever(self, stop: threading.Event) -> None:
        first_sync = threading.Event()

        def sync_loop():
            while not stop.is_set():
                try:
                    self.sync()
                except DeviceRevoked:
                    log.warning("Thiết bị đã bị phụ huynh gỡ khỏi tài khoản — agent dừng.")
                    stop.set()
                except Exception:
                    log.exception("Đồng bộ lỗi")
                first_sync.set()
                stop.wait(SYNC_EVERY_SEC)

        if self.syncer is not None and str(self.syncer.client.http.base_url):
            ctx = self.syncer.client.ssl_context
            WsCommandClient(
                lambda: to_ws_url(str(self.syncer.client.http.base_url)),  # base_url đổi khi tìm lại được server
                token_provider=lambda: self.store.get("access_token") or "",
                on_command=self.commands.put,
                stop=stop,
                refresh_auth=self._refresh_identity,
                ssl_context=ctx,
                check_peer=(lambda der: check_pin(self.store, der)) if ctx is not None else None,
                tls_name=self.store.get("tls_name"),
            ).start()

        if self.syncer is not None:
            threading.Thread(target=sync_loop, name="ogk-sync", daemon=True).start()
            # máy mới ghép đôi chưa có chính sách: chờ lần đồng bộ đầu (có giới hạn) trước khi áp mặc định
            first_sync.wait(FIRST_SYNC_WAIT_SEC)
        while not stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("tick lỗi")
            stop.wait(1)


def open_store(settings: AgentSettings) -> LocalStore:
    return LocalStore(settings.data / "agent.db")


def server_client(settings: AgentSettings, store: LocalStore) -> ServerClient:
    """https: chỉ tin CA trong data dir + ghim vân tay (F5); http: chỉ cho demo trong lab.

    Có kv tls_name: kiểm chứng chỉ theo tên cố định đó thay cho địa chỉ IP trong URL.
    """
    if not settings.server_url.lower().startswith("https://"):
        log.warning("Kết nối server qua http:// không mã hóa — chỉ dùng cho demo trong lab.")
        return ServerClient(httpx.Client(base_url=settings.server_url, timeout=10), store)
    ctx = make_ssl_context(settings.ca if settings.ca.exists() else None)

    def pin_hook(response: httpx.Response) -> None:
        check_pin(store, response_cert(response))

    hooks = {"response": [pin_hook]}
    tls_name = store.get("tls_name")
    if tls_name:
        pin_at_handshake(ctx, store)
        hooks["request"] = [lambda request: request.extensions.update(sni_hostname=tls_name)]
    # server gia đình nằm trong LAN: không đi qua proxy của hệ thống (proxy cũng bỏ qua sni_hostname)
    http = httpx.Client(base_url=settings.server_url, timeout=10, verify=ctx, event_hooks=hooks,
                        trust_env=not tls_name)
    return ServerClient(http, store, ssl_context=ctx)


def _load_categories(settings: AgentSettings) -> CategoryDB:
    for cand in (
        settings.data / "categories.csv",
        Path(__file__).resolve().parents[2] / "data" / "categories.csv",
    ):
        if cand.exists():
            return CategoryDB.load(cand)
    return CategoryDB()


def build_agent(
    settings: AgentSettings,
    lock: Callable[[], None] | None = None,
    *,
    watchdog_launch: Callable[[], int | None] | None = None,
) -> Agent:
    """Dựng Agent thật trên Windows. Cần đã ghép đôi (store có device_id, child_id)."""
    from ogk.agent import winsys

    store = open_store(settings)
    if store.get("child_id") is None:
        raise RuntimeError("Chưa ghép đôi: chạy `python -m ogk.agent enroll` trước")
    clock = TrustedClock(store)
    cache = PolicyCache(store, load_pem_public_key(settings.pubkey.read_bytes()), int(store.get("child_id")))
    syncer = Syncer(server_client(settings, store), store, cache, clock)
    ipc = IpcState()
    budgets = CategoryBudgets(store)
    cats = _load_categories(settings)
    agent = Agent(
        store, cache, clock, Limiter(store), syncer,
        tz=ZoneInfo(settings.tz),
        is_locked=winsys.session_locked,
        idle_seconds=winsys.user_idle_seconds,
        lock=lock or winsys.lock_workstation,
        ipc=ipc,
        budgets=budgets,
        cats=cats,
        child_name=store.get("child_name") or "",
        parent_email=store.get("parent_email") or "",
        watchdog_launch=watchdog_launch,
    )
    agent.apps = AppController(
        policy=lambda: cache.effective(clock.now()),
        exhausted=lambda: agent.exhausted,
        on_event=lambda t, s, dur: agent._event(t, s, dur, policy_id=cache.version),
        on_block=agent.notify_app_block,
        # venv: Scripts\python.exe chỉ là trình chuyển hướng, python thật nằm ở _base_executable
        agent_dir=[Path(sys.executable).parent, Path(sys._base_executable).parent],
    )
    return agent


def start_dns(agent: Agent, port: int, *, redirect: bool, net=netconfig, proxy_cls=DnsProxy,
              strict: bool = True) -> list[DnsProxy]:
    """Bật proxy DNS 127.0.0.1 + ::1; redirect=True thì trỏ DNS hệ thống về localhost.

    strict=False (service): lỗi → ghi log + sự kiện, khôi phục DNS nếu lần trước còn trỏ về localhost, trả [].
    """
    store = agent.store
    proxies: list[DnsProxy] = []
    try:
        raw = store.get("saved_dns") if store.get("dns_redirected") == "1" else None
        # lần trước tắt máy/crash khi DNS còn là 127.0.0.1 → dùng lại bản gốc đã lưu, không ghi đè
        saved = json.loads(raw) if raw else net.current_dns()
        try:
            dhcp = net.current_dhcp_dns()
        except Exception:
            dhcp = {}
        upstream = net.upstream_from(saved, dhcp)
        v4 = proxy_cls("127.0.0.1", port, upstream, agent.decide_dns, agent.on_dns_query)
        v4.start()
        proxies.append(v4)
        v6 = proxy_cls("::1", port, upstream, agent.decide_dns, agent.on_dns_query)
        try:
            v6.start()
            proxies.append(v6)
        except OSError as exc:
            log.warning("Không bật được proxy DNS IPv6 trên cổng %d: %s", port, exc)
        if redirect:
            store.set("saved_dns", json.dumps(saved, ensure_ascii=False))
            store.set("dns_redirected", "1")  # đặt cờ trước khi đổi để crash giữa chừng vẫn khôi phục được
            net.point_dns_to_localhost()
        return proxies
    except Exception:
        if strict:
            for p in proxies:
                p.stop()
            raise
        log.exception("Không bật được proxy DNS — agent vẫn chạy phần còn lại")
        agent._event("unlock_request", "dns_proxy_failed")
        stop_dns(agent, proxies, net=net)
        return []


def stop_dns(agent: Agent, proxies: list[DnsProxy], *, net=netconfig) -> None:
    """Tắt proxy và khôi phục DNS gốc nếu cờ dns_redirected còn; chỉ xóa cờ khi khôi phục xong."""
    for p in proxies:
        p.stop()
    store = agent.store
    if store.get("dns_redirected") != "1":
        return
    try:
        net.restore_dns(json.loads(store.get("saved_dns") or "{}"))
    except Exception:
        log.exception("Khôi phục DNS lỗi")
        return
    store.delete("dns_redirected")
