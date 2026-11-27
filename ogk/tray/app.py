"""Logic thuần (không phụ thuộc GUI) và bộ điều khiển đồng bộ IPC cho tray UI."""
import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Literal

import httpx

from ogk.agent.config import AgentSettings
from ogk.agent.ipc import load_tray_token

log = logging.getLogger("ogk.tray")

STARTUP_NOTICE_TEXT = "OGK đang hỗ trợ con dùng máy..."
BLOCK_COOLDOWN_SEC = 60.0

_ACTION_LABELS = {
    "policy_updated": "📝 Phụ huynh đã cập nhật quy tắc sử dụng",
    "policy_update": "📝 Phụ huynh đã cập nhật quy tắc sử dụng",
    "command_add_time": "⏰ Phụ huynh đã cộng thêm giờ",
    "add_time": "⏰ Phụ huynh đã cộng thêm giờ",
    "override_granted": "⏰ Phụ huynh đã cộng thêm giờ",
    "command_lock": "🔒 Phụ huynh đã tạm khóa máy",
    "lock": "🔒 Phụ huynh đã tạm khóa máy",
    "command_unlock": "🔓 Phụ huynh đã mở khóa máy",
    "unlock": "🔓 Phụ huynh đã mở khóa máy",
    "command_wipe": "🧹 Phụ huynh đã yêu cầu xóa dữ liệu thiết bị",
    "request_decided": "💬 Phụ huynh đã trả lời yêu cầu của con",
    "child_request": "🙋 Con đã gửi yêu cầu tới phụ huynh",
    "child_data_deleted": "🧹 Dữ liệu hoạt động của con đã được xóa",
    "device_enrolled": "💻 Thiết bị đã kết nối với tài khoản phụ huynh",
    "device_revoked": "🔌 Thiết bị đã được gỡ kết nối khỏi tài khoản phụ huynh",
    "child_access_set": "🔑 Phụ huynh đã cập nhật mật khẩu xem báo cáo của con",
    "child_created": "👶 Phụ huynh đã tạo hồ sơ cho con",
}


def format_tooltip(status: dict) -> str:
    """Định dạng dòng chú thích hiển thị khi rê chuột vào biểu tượng khay."""
    state = status.get("state", "ok")
    if state == "locked":
        return "OGK — Đã khóa"
    if state == "grace":
        return "OGK — Ân hạn lưu bài"
    rem = max(0, int(status.get("remaining_sec") or 0))
    if 0 < rem < 60:
        return f"OGK — Còn {rem} giây"
    return f"OGK — Còn {rem // 60} phút"


def classify_notice(notice: dict) -> Literal["toast", "grace_window", "block_window", "ignore"]:
    """Phân loại thông báo từ agent sang hành động giao diện tương ứng."""
    kind = notice.get("kind")
    if kind in {"started", "warning", "locked", "request_answered"}:
        return "toast"
    if kind == "grace":
        return "grace_window"
    if kind in {"blocked_app", "blocked_domain"}:
        return "block_window"
    return "ignore"


def format_block_details(notice: dict) -> dict:
    """Chuẩn hóa nội dung cửa sổ giải thích khi chặn ứng dụng hoặc trang web."""
    kind = notice.get("kind", "")
    subject = str(notice.get("subject", ""))
    default_title = "Ứng dụng tạm thời bị chặn" if kind == "blocked_app" else "Trang web tạm thời bị chặn"
    can_request = bool(notice.get("can_request", False))
    if can_request:
        unblock_label = (
            "Con nghĩ ứng dụng này bị chặn nhầm"
            if subject.strip().lower().endswith(".exe")
            else "Con nghĩ trang này bị chặn nhầm"
        )
        buttons = ["Xin thêm giờ", unblock_label]
    else:
        buttons = []
    return {
        "title": notice.get("title") or default_title,
        "subject": subject,
        "reason": notice.get("reason") or notice.get("message") or "Theo quy định của phụ huynh",
        "rule_by": notice.get("rule_by") or "Phụ huynh",
        "can_request": can_request,
        "buttons": buttons,
    }


def format_today_summary(report: dict, status: dict | None = None) -> dict:
    """Tạo tóm tắt thân thiện cho trẻ kèm emoji và thanh tiến độ."""
    daily = report.get("daily") or []
    if status and status.get("used_sec") is not None:
        used_sec = max(0, int(status["used_sec"]))
        used_min = used_sec // 60
    else:
        used_min = int(daily[-1].get("minutes", 0)) if daily else 0
        used_sec = used_min * 60

    remaining_sec = max(0, int(status.get("remaining_sec") or 0)) if status else 0
    remaining_min = remaining_sec // 60

    total_sec = used_sec + remaining_sec
    if status and total_sec > 0:
        progress_pct = min(100, max(0, round(used_sec * 100 / total_sec)))
    elif status and status.get("state") == "locked" and used_sec > 0:
        progress_pct = 100
    else:
        progress_pct = 0

    filled = round(progress_pct / 10)
    progress_bar = "█" * filled + "░" * (10 - filled)

    child_name = (status or {}).get("child_name") or "con"
    if status:
        headline = f"📊 Hôm nay {child_name} đã dùng {used_min} phút (còn {remaining_min} phút)"
    else:
        headline = f"📊 Hôm nay {child_name} đã dùng {used_min} phút"

    top_apps = report.get("top_apps") or []
    apps_lines = [f"• {a.get('name', '?')}: {a.get('minutes', 0)} phút" for a in top_apps[:10]]
    apps_summary = "💻 Ứng dụng hay dùng: " + (", ".join(f"{a.get('name', '?')} ({a.get('minutes', 0)}p)" for a in top_apps[:5]) if top_apps else "chưa có dữ liệu")

    top_domains = report.get("top_domains") or []
    domains_lines = [f"• {d.get('domain', '?')}: {d.get('count', 0)} lần" for d in top_domains[:10]]
    domains_summary = "🌐 Trang web đã mở: " + (", ".join(f"{d.get('domain', '?')} ({d.get('count', 0)} lần)" for d in top_domains[:5]) if top_domains else "chưa có dữ liệu")

    blocked = report.get("blocked") or {}
    blocked_apps = int(blocked.get("apps", 0))
    blocked_domains = int(blocked.get("domains", 0))
    blocked_summary = f"🛡️ Đã chặn theo luật: {blocked_apps} ứng dụng, {blocked_domains} trang web"

    pending = int(report.get("pending_requests", 0))
    pending_line = f"⏳ Yêu cầu đang chờ phụ huynh trả lời: {pending}" if pending else "✅ Không có yêu cầu nào đang chờ"

    text = "\n".join([
        headline,
        f"⏱️ Tiến độ thời gian: [{progress_bar}] {progress_pct}%",
        apps_summary,
        domains_summary,
        blocked_summary,
        pending_line,
    ])
    return {
        "headline": headline,
        "used_min": used_min,
        "remaining_min": remaining_min,
        "progress_pct": progress_pct,
        "progress_bar": progress_bar,
        "apps_lines": apps_lines,
        "domains_lines": domains_lines,
        "apps_summary": apps_summary,
        "domains_summary": domains_summary,
        "blocked_summary": blocked_summary,
        "pending_requests": pending,
        "text": text,
    }


def _parse_json_field(value: object) -> dict | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def format_rule_log(entries: list[dict]) -> list[str]:
    """Chuyển nhật ký kiểm toán từ server thành các dòng dễ hiểu cho trẻ."""
    lines: list[str] = []
    for entry in entries:
        action = str(entry.get("action") or "")
        label = _ACTION_LABELS.get(action, f"📌 Thay đổi: {action or 'không rõ'}")
        ts = str(entry.get("ts") or "")
        when = ts[:16].replace("T", " ") if ts else ""
        new_data = _parse_json_field(entry.get("new_json")) or _parse_json_field(entry.get("new"))

        extra = ""
        if isinstance(new_data, dict):
            if action in {"command_add_time", "add_time", "override_granted"}:
                mins = new_data.get("arg") if "arg" in new_data else new_data.get("minutes")
                if mins is not None:
                    extra = f" (+{mins} phút)"
            elif action == "request_decided":
                status = new_data.get("status")
                if status == "approved" or new_data.get("approve") is True:
                    extra = " (đồng ý)"
                elif status == "denied" or new_data.get("approve") is False:
                    extra = " (từ chối)"
                resp = str(new_data.get("response") or "").strip()
                if resp:
                    extra += f": {resp}"
            elif action in {"policy_updated", "policy_update"} and "version" in new_data:
                extra = f" (phiên bản {new_data['version']})"
            elif action == "child_request" and new_data.get("subject"):
                extra = f" ({new_data['subject']})"

        prefix = f"[{when}] " if when else ""
        lines.append(f"{prefix}{label}{extra}")
    return lines


def _default_token_loader() -> str:
    return load_tray_token(AgentSettings().data)


class IpcClient:
    """Client HTTP gọi về agent tại 127.0.0.1 kèm header X-OGK-Token."""

    def __init__(
        self,
        base_url: str,
        token: str,
        client: httpx.Client | None = None,
        *,
        token_loader: Callable[[], str] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._headers = {"X-OGK-Token": token}
        self._owns_client = client is None
        self._client = client or httpx.Client(base_url=self._base_url, timeout=5.0)
        self._token_loader = token_loader or _default_token_loader

    def _url(self, path: str) -> str:
        return path if str(self._client.base_url) else f"{self._base_url}{path}"

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        r = self._client.request(method, self._url(path), headers=self._headers, **kwargs)
        if r.status_code == 401 and self._token_loader is not None:
            try:
                new_token = self._token_loader()
            except (OSError, ValueError):
                new_token = ""
            if new_token:
                self._headers["X-OGK-Token"] = new_token
                r = self._client.request(method, self._url(path), headers=self._headers, **kwargs)
        r.raise_for_status()
        return r

    def get_status(self) -> dict:
        return self._request("GET", "/status").json()

    def get_notices(self, after: int = 0) -> list[dict]:
        return self._request("GET", "/notices", params={"after": after}).json()

    def post_heartbeat(self, idle_sec: float | None) -> dict:
        return self._request("POST", "/heartbeat", json={"idle_sec": idle_sec}).json()

    def post_request(self, kind: str, subject: str = "", note: str = "") -> dict:
        return self._request("POST", "/requests", json={"kind": kind, "subject": subject, "note": note}).json()

    def get_report(self) -> dict:
        return self._request("GET", "/report").json()

    def get_rule_log(self) -> list[dict]:
        return self._request("GET", "/rule-log").json()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()


class TrayController:
    """Điều phối poll trạng thái/thông báo, gửi heartbeat và yêu cầu của trẻ."""

    BLOCK_COOLDOWN_SEC = BLOCK_COOLDOWN_SEC

    def __init__(
        self,
        client: IpcClient,
        *,
        on_status: Callable[[dict], None] | None = None,
        on_toast: Callable[[dict], None] | None = None,
        on_grace: Callable[[dict], None] | None = None,
        on_block: Callable[[dict], None] | None = None,
        idle_fn: Callable[[], float | None] | None = None,
        is_block_open: Callable[[str], bool] | None = None,
        mono: Callable[[], float] = time.monotonic,
        poll_interval: float = 1.0,
        heartbeat_interval: float = 5.0,
        on_rejected: Callable[[], None] | None = None,
    ) -> None:
        self._client = client
        self._on_rejected = on_rejected
        self._rejects = 0
        self.rejected = False  # agent từ chối heartbeat 3 lần liền: đây không phải tray của agent
        self._on_status = on_status
        self._on_toast = on_toast
        self._on_grace = on_grace
        self._on_block = on_block
        self._idle_fn = idle_fn
        self._is_block_open = is_block_open
        self._mono = mono
        self.poll_interval = poll_interval
        self.heartbeat_interval = heartbeat_interval
        self.last_id = 0
        self.boot_id: str | None = None
        self._initialized = False
        self._last_block_shown: dict[tuple[str, str], float] = {}
        self.last_status: dict | None = None

    def send_heartbeat(self) -> dict:
        idle = self._idle_fn() if self._idle_fn is not None else None
        resp = self._client.post_heartbeat(idle)
        self._rejects = self._rejects + 1 if resp.get("ok") is False else 0
        if self._rejects >= 3 and not self.rejected:
            self.rejected = True
            if self._on_rejected is not None:
                self._on_rejected()
        return resp

    def _should_open_block(self, notice: dict) -> bool:
        subj_key = str(notice.get("subject") or "").strip().lower()
        if self._is_block_open is not None and self._is_block_open(subj_key):
            return False
        rate_key = (str(notice.get("kind") or ""), subj_key)
        now = self._mono()
        prev = self._last_block_shown.get(rate_key)
        if prev is not None and (now - prev) < self.BLOCK_COOLDOWN_SEC:
            return False
        self._last_block_shown[rate_key] = now
        return True

    def poll_once(self) -> list[dict]:
        status = self._client.get_status()
        self.last_status = status
        if self._on_status is not None:
            self._on_status(status)

        new_boot_id = status.get("boot_id")
        if not self._initialized:
            self.boot_id = new_boot_id
            notices = self._client.get_notices(after=0)
            self.last_id = max((int(n.get("id", 0)) for n in notices), default=0)
            self._initialized = True
            return []

        if new_boot_id is not None and new_boot_id != self.boot_id:
            self.boot_id = new_boot_id
            self.last_id = 0

        notices = self._client.get_notices(after=self.last_id)
        for notice in notices:
            nid = int(notice.get("id", 0))
            if nid > self.last_id:
                self.last_id = nid
            action = classify_notice(notice)
            if action == "toast" and self._on_toast is not None:
                self._on_toast(notice)
            elif action == "grace_window" and self._on_grace is not None:
                self._on_grace(notice)
            elif action == "block_window" and self._on_block is not None and self._should_open_block(notice):
                self._on_block(notice)
        return notices

    def submit_request(self, kind: str, subject: str = "", note: str = "") -> dict:
        return self._client.post_request(kind, subject=subject, note=note)

    def run_loop(self, stop: threading.Event) -> None:
        """Vòng lặp nền gửi heartbeat và lấy thông báo từ agent."""
        ticks_per_hb = max(1, round(self.heartbeat_interval / max(0.1, self.poll_interval)))
        step = 0
        while not stop.is_set() and not self.rejected:
            try:
                if step % ticks_per_hb == 0:
                    self.send_heartbeat()
                self.poll_once()
            except Exception:
                log.debug("Lỗi trao đổi IPC với agent", exc_info=True)
            step += 1
            stop.wait(self.poll_interval)
