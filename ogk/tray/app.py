"""Logic thuần (không phụ thuộc GUI) và bộ điều khiển đồng bộ IPC cho tray UI."""
import logging
import threading
from collections.abc import Callable
from typing import Literal

import httpx

log = logging.getLogger("ogk.tray")

STARTUP_NOTICE_TEXT = "OGK đang hỗ trợ con dùng máy..."

_ACTION_LABELS = {
    "policy_updated": "📝 Phụ huynh đã cập nhật quy tắc sử dụng",
    "policy_update": "📝 Phụ huynh đã cập nhật quy tắc sử dụng",
    "add_time": "⏰ Phụ huynh đã cộng thêm giờ",
    "override_granted": "⏰ Phụ huynh đã cộng thêm giờ",
    "lock": "🔒 Phụ huynh đã tạm khóa máy",
    "unlock": "🔓 Phụ huynh đã mở khóa máy",
    "request_decided": "💬 Phụ huynh đã trả lời yêu cầu của con",
    "child_request": "🙋 Con đã gửi yêu cầu tới phụ huynh",
    "child_data_deleted": "🧹 Dữ liệu hoạt động đã được xóa",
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
    default_title = "Ứng dụng tạm thời bị chặn" if kind == "blocked_app" else "Trang web tạm thời bị chặn"
    return {
        "title": notice.get("title") or default_title,
        "subject": notice.get("subject", ""),
        "reason": notice.get("reason") or notice.get("message") or "Theo quy định của phụ huynh",
        "rule_by": notice.get("rule_by") or "Phụ huynh",
        "can_request": bool(notice.get("can_request", False)),
        "buttons": ["Xin thêm giờ", "Con nghĩ trang này bị chặn nhầm"],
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


def format_rule_log(entries: list[dict]) -> list[str]:
    """Chuyển nhật ký kiểm toán thành các dòng dễ hiểu cho trẻ."""
    lines: list[str] = []
    for entry in entries:
        action = str(entry.get("action") or "")
        label = _ACTION_LABELS.get(action, f"📌 Thay đổi: {action or 'không rõ'}")
        ts = str(entry.get("ts") or "")
        when = ts[:16].replace("T", " ") if ts else ""
        new_data = entry.get("new")
        extra = ""
        if isinstance(new_data, dict):
            if "minutes" in new_data:
                extra = f" (+{new_data['minutes']} phút)"
            elif "approve" in new_data:
                extra = " (đồng ý)" if new_data["approve"] else " (chưa đồng ý)"
        prefix = f"[{when}] " if when else ""
        lines.append(f"{prefix}{label}{extra}")
    return lines


class IpcClient:
    """Client HTTP gọi về agent tại 127.0.0.1 kèm header X-OGK-Token."""

    def __init__(self, base_url: str, token: str, client: httpx.Client | None = None) -> None:
        self._base_url = base_url.rstrip("/")
        self._headers = {"X-OGK-Token": token}
        self._owns_client = client is None
        self._client = client or httpx.Client(base_url=self._base_url, timeout=5.0)

    def _url(self, path: str) -> str:
        return path if str(self._client.base_url) else f"{self._base_url}{path}"

    def get_status(self) -> dict:
        r = self._client.get(self._url("/status"), headers=self._headers)
        r.raise_for_status()
        return r.json()

    def get_notices(self, after: int = 0) -> list[dict]:
        r = self._client.get(self._url("/notices"), params={"after": after}, headers=self._headers)
        r.raise_for_status()
        return r.json()

    def post_heartbeat(self, idle_sec: float | None) -> dict:
        r = self._client.post(self._url("/heartbeat"), json={"idle_sec": idle_sec}, headers=self._headers)
        r.raise_for_status()
        return r.json()

    def post_request(self, kind: str, subject: str = "", note: str = "") -> dict:
        r = self._client.post(
            self._url("/requests"),
            json={"kind": kind, "subject": subject, "note": note},
            headers=self._headers,
        )
        r.raise_for_status()
        return r.json()

    def get_report(self) -> dict:
        r = self._client.get(self._url("/report"), headers=self._headers)
        r.raise_for_status()
        return r.json()

    def get_rule_log(self) -> list[dict]:
        r = self._client.get(self._url("/rule-log"), headers=self._headers)
        r.raise_for_status()
        return r.json()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()


class TrayController:
    """Điều phối poll trạng thái/thông báo, gửi heartbeat và yêu cầu của trẻ."""

    def __init__(
        self,
        client: IpcClient,
        *,
        on_status: Callable[[dict], None] | None = None,
        on_toast: Callable[[dict], None] | None = None,
        on_grace: Callable[[dict], None] | None = None,
        on_block: Callable[[dict], None] | None = None,
        idle_fn: Callable[[], float | None] | None = None,
        poll_interval: float = 1.0,
        heartbeat_interval: float = 5.0,
    ) -> None:
        self._client = client
        self._on_status = on_status
        self._on_toast = on_toast
        self._on_grace = on_grace
        self._on_block = on_block
        self._idle_fn = idle_fn
        self.poll_interval = poll_interval
        self.heartbeat_interval = heartbeat_interval
        self.last_id = 0
        self.last_status: dict | None = None

    def send_heartbeat(self) -> dict:
        idle = self._idle_fn() if self._idle_fn is not None else None
        return self._client.post_heartbeat(idle)

    def poll_once(self) -> list[dict]:
        status = self._client.get_status()
        self.last_status = status
        if self._on_status is not None:
            self._on_status(status)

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
            elif action == "block_window" and self._on_block is not None:
                self._on_block(notice)
        return notices

    def submit_request(self, kind: str, subject: str = "", note: str = "") -> dict:
        return self._client.post_request(kind, subject=subject, note=note)

    def run_loop(self, stop: threading.Event) -> None:
        """Vòng lặp nền gửi heartbeat và lấy thông báo từ agent."""
        ticks_per_hb = max(1, round(self.heartbeat_interval / max(0.1, self.poll_interval)))
        step = 0
        while not stop.is_set():
            try:
                if step % ticks_per_hb == 0:
                    self.send_heartbeat()
                self.poll_once()
            except Exception:
                log.debug("Lỗi trao đổi IPC với agent", exc_info=True)
            step += 1
            stop.wait(self.poll_interval)
