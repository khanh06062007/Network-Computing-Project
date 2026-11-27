"""Giao tiếp nội bộ (IPC) giữa agent và tray UI qua HTTP JSON tại 127.0.0.1."""
import hmac
import json
import logging
import queue
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import psutil

log = logging.getLogger("ogk.agent.ipc")

NOTICE_KINDS = frozenset({
    "started",
    "warning",
    "grace",
    "locked",
    "blocked_app",
    "blocked_domain",
    "request_answered",
})

_DEFAULT_STATUS = {
    "state": "ok",
    "remaining_sec": 0,
    "reason": None,
    "used_sec": 0,
    "policy_version": 0,
    "online": True,
    "child_name": "",
}

_DEFAULT_REPORT = {
    "daily": [],
    "top_apps": [],
    "top_domains": [],
    "blocked": {"apps": 0, "domains": 0},
    "pending_requests": 0,
}

_MAX_BODY_BYTES = 65536


def ensure_tray_token(data_dir: Path) -> str:
    """Tạo token ngẫu nhiên mới tại data_dir/tray/token mỗi lần agent khởi động."""
    path = Path(data_dir) / "tray" / "token"
    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    path.write_text(token, encoding="utf-8")
    return token


def load_tray_token(data_dir: Path) -> str:
    """Đọc token IPC từ data_dir/tray/token."""
    path = Path(data_dir) / "tray" / "token"
    token = path.read_text(encoding="utf-8").strip()
    if not token:
        raise ValueError("Token khay hệ thống bị rỗng")
    return token


def peer_pid_of_port(peer_port: int, server_port: int) -> int | None:
    """PID của tiến trình giữ đầu client của kết nối TCP loopback peer_port -> server_port."""
    for c in psutil.net_connections(kind="tcp"):
        if c.pid and c.laddr and c.raddr and c.laddr.port == peer_port and c.raddr.port == server_port:
            return c.pid
    return None


def parent_pids(pid: int) -> list[int]:
    try:
        return [p.pid for p in psutil.Process(pid).parents()]
    except psutil.Error:
        return []


def process_create_time(pid: int) -> float | None:
    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


class _RequestQueue:
    """Hàng đợi thread-safe giới hạn dung lượng, hỗ trợ cả queue.Queue lẫn len()/duyệt."""

    def __init__(self, maxsize: int = 20) -> None:
        self._maxsize = maxsize
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._items: deque[dict] = deque()

    def put(self, item: dict) -> None:
        with self._cond:
            if self._maxsize > 0 and len(self._items) >= self._maxsize:
                raise queue.Full
            self._items.append(item)
            self._cond.notify()

    def put_nowait(self, item: dict) -> None:
        self.put(item)

    def get_nowait(self) -> dict:
        with self._lock:
            if not self._items:
                raise queue.Empty
            return self._items.popleft()

    def get(self, block: bool = True, timeout: float | None = None) -> dict:
        with self._cond:
            if not self._items:
                if not block:
                    raise queue.Empty
                if not self._cond.wait_for(lambda: bool(self._items), timeout=timeout):
                    raise queue.Empty
            return self._items.popleft()

    def empty(self) -> bool:
        with self._lock:
            return not self._items

    def qsize(self) -> int:
        with self._lock:
            return len(self._items)

    def __len__(self) -> int:
        return self.qsize()

    def __iter__(self):
        with self._lock:
            return iter(list(self._items))

    def __getitem__(self, idx: int) -> dict:
        with self._lock:
            return list(self._items)[idx]


class IpcState:
    """Trạng thái dùng chung thread-safe giữa agent và máy chủ IPC cục bộ."""

    def __init__(self, mono: Callable[[], float] = time.monotonic) -> None:
        self._mono = mono
        self._lock = threading.Lock()
        self.boot_id = secrets.token_hex(8)
        self._status: dict = dict(_DEFAULT_STATUS)
        self._notices: deque[dict] = deque(maxlen=100)
        self._next_id = 0
        self.last_tray_seen: float = float("-inf")
        self.idle_sec: float | None = None
        self.requests = _RequestQueue(maxsize=20)
        self.report_provider: Callable[[], dict] | None = None
        self.audit_provider: Callable[[], list[dict]] | None = None
        self.status_provider: Callable[[], dict] | None = None
        # G2: chỉ tray do agent khởi chạy (hoặc tiến trình con của nó) được báo idle/còn sống
        self.tray_pid: int | None = None
        self.tray_ctime: float | None = None  # create_time của tray: chống PID bị cấp lại cho tiến trình khác
        self.trust_any_peer = False  # console --no-tray: chỉ để thử
        self.on_spoof: Callable[[], None] | None = None
        self.peer_pid: Callable[[int, int], int | None] = peer_pid_of_port
        self.parent_pids: Callable[[int], list[int]] = parent_pids
        self.create_time: Callable[[int], float | None] = process_create_time

    def set_tray(self, pid: int) -> None:
        """Ghi nhớ tray do agent khởi chạy: PID + create_time (cả hai phải khớp khi kiểm tra peer)."""
        self.tray_pid, self.tray_ctime = pid, self.create_time(pid)

    def is_tray_peer(self, peer_port: int, server_port: int) -> bool:
        if self.trust_any_peer:
            return True
        root = self.tray_pid
        if not root or self.tray_ctime is None or self.create_time(root) != self.tray_ctime:
            return False
        try:
            pid = self.peer_pid(peer_port, server_port)
        except Exception:
            log.exception("Không tra được PID của peer IPC")
            return False
        return pid is not None and (pid == root or root in self.parent_pids(pid))

    def update_status(self, **kwargs) -> None:
        with self._lock:
            self._status.update(kwargs)

    def status(self) -> dict:
        with self._lock:
            snap = dict(self._status)
            provider = self.status_provider
        provided = provider() if provider is not None else None
        merged = dict(_DEFAULT_STATUS)
        merged.update(snap)
        if provided:
            merged.update(provided)
        merged["boot_id"] = self.boot_id
        return merged

    def push_notice(
        self,
        kind: str,
        title: str,
        message: str,
        subject: str = "",
        rule_by: str = "",
        can_request: bool = False,
    ) -> dict:
        if kind not in NOTICE_KINDS:
            raise ValueError(f"Loại thông báo không hợp lệ: {kind}")
        with self._lock:
            self._next_id += 1
            notice = {
                "id": self._next_id,
                "kind": kind,
                "title": title,
                "message": message,
                "subject": subject,
                "rule_by": rule_by,
                "can_request": bool(can_request),
            }
            self._notices.append(notice)
            return dict(notice)

    def notices(self, after: int = 0) -> list[dict]:
        with self._lock:
            return [dict(n) for n in self._notices if n["id"] > after]

    def tray_seen(self, idle_sec: float | None) -> None:
        with self._lock:
            self.idle_sec = idle_sec
            self.last_tray_seen = self._mono()


class _ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _make_handler(state: IpcState, token: str) -> type[BaseHTTPRequestHandler]:
    token_bytes = token.encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            log.debug("IPC %s", format % args)

        def _send_json(self, code: int, payload: object) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _authorized(self) -> bool:
            got = self.headers.get("X-OGK-Token") or ""
            return hmac.compare_digest(got.encode("utf-8"), token_bytes)

        def _read_json(self) -> dict | None:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return None
            if length < 0 or length > _MAX_BODY_BYTES:
                return None
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None
            return data if isinstance(data, dict) else None

        def do_GET(self) -> None:  # noqa: N802
            if not self._authorized():
                self._send_json(401, {"error": "unauthorized"})
                return
            parsed = urlparse(self.path)
            if parsed.path == "/status":
                self._send_json(200, state.status())
            elif parsed.path == "/notices":
                qs = parse_qs(parsed.query)
                try:
                    after = int(qs.get("after", ["0"])[0])
                except ValueError:
                    self._send_json(422, {"error": "after không hợp lệ"})
                    return
                self._send_json(200, state.notices(after=after))
            elif parsed.path == "/report":
                provider = state.report_provider
                data = provider() if provider is not None else dict(_DEFAULT_REPORT)
                self._send_json(200, data)
            elif parsed.path == "/rule-log":
                provider = state.audit_provider
                data = provider() if provider is not None else []
                self._send_json(200, data)
            else:
                self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorized():
                self._send_json(401, {"error": "unauthorized"})
                return
            parsed = urlparse(self.path)
            body = self._read_json()
            if body is None:
                self._send_json(422, {"error": "json không hợp lệ"})
                return

            if parsed.path == "/heartbeat":
                idle = body.get("idle_sec")
                if idle is not None and (isinstance(idle, bool) or not isinstance(idle, (int, float))):
                    self._send_json(422, {"error": "idle_sec không hợp lệ"})
                    return
                if not state.is_tray_peer(self.client_address[1], self.server.server_address[1]):
                    if state.on_spoof is not None:
                        state.on_spoof()
                    self._send_json(200, {"ok": False})
                    return
                state.tray_seen(float(idle) if idle is not None else None)
                self._send_json(200, {"ok": True})
            elif parsed.path == "/requests":
                kind = body.get("kind")
                subject = body.get("subject", "")
                note = body.get("note", "")
                if (
                    kind not in {"more_time", "unblock"}
                    or not isinstance(subject, str)
                    or not isinstance(note, str)
                    or len(subject) > 253
                    or len(note) > 500
                ):
                    self._send_json(422, {"error": "dữ liệu yêu cầu không hợp lệ"})
                    return
                try:
                    state.requests.put_nowait({"kind": kind, "subject": subject, "note": note})
                except queue.Full:
                    self._send_json(429, {"error": "hàng đợi yêu cầu đã đầy"})
                    return
                self._send_json(201, {"queued": True})
            else:
                self._send_json(404, {"error": "not_found"})

    return Handler


class IpcServer:
    """Máy chủ HTTP JSON cục bộ phục vụ tray UI."""

    def __init__(self, state: IpcState, token: str, port: int = 47800, host: str = "127.0.0.1") -> None:
        self.state = state
        self.token = token
        self.host = host
        self.port = port
        self._httpd: _ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._httpd is not None:
            return
        self._httpd = _ThreadingHTTPServer((self.host, self.port), _make_handler(self.state, self.token))
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="ogk-ipc", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        httpd, self._httpd = self._httpd, None
        thread, self._thread = self._thread, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if thread is not None:
            thread.join(timeout=2.0)
