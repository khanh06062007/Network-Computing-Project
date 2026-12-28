"""WebSocket client nhận lệnh từ server theo thời gian thực với backoff tự động."""
from __future__ import annotations

import json
import logging
import ssl
import threading
import time
from collections.abc import Callable

import websockets.sync.client

from ogk.agent.sync import DeviceRevoked

log = logging.getLogger("ogk.agent")


def to_ws_url(url: str) -> str:
    """Chuyển HTTP/HTTPS URL của server sang ws(s)://.../ws/device."""
    u = url.strip().rstrip("/")
    if u.startswith("https://"):
        u = "wss://" + u[len("https://"):]
    elif u.startswith("http://"):
        u = "ws://" + u[len("http://"):]
    elif not (u.startswith("ws://") or u.startswith("wss://")):
        u = "ws://" + u
    if not u.endswith("/ws/device"):
        u = f"{u}/ws/device"
    return u


class WsCommandClient:
    """Kết nối WebSocket tới /ws/device và đẩy lệnh nhận được về agent."""

    def __init__(
        self,
        ws_url: str | Callable[[], str],
        token_provider: Callable[[], str],
        on_command: Callable[[dict], None],
        stop: threading.Event,
        *,
        refresh_auth: Callable[[], None] | None = None,
        connect_fn=websockets.sync.client.connect,
        min_backoff: float = 2.0,
        max_backoff: float = 60.0,
        mono: Callable[[], float] = time.monotonic,
        ssl_context: ssl.SSLContext | None = None,
        check_peer: Callable[[bytes], None] | None = None,
        tls_name: str | None = None,
    ) -> None:
        self.ws_url = ws_url if callable(ws_url) else lambda: ws_url  # hỏi lại mỗi lần nối (server có thể đổi IP)
        self.token_provider = token_provider
        self.on_command = on_command
        self.stop = stop
        self.refresh_auth = refresh_auth
        self.connect_fn = connect_fn
        self.min_backoff = min_backoff
        self.max_backoff = max_backoff
        self.mono = mono
        self.ssl_context = ssl_context
        self.check_peer = check_peer  # nhận DER chứng chỉ server, raise PinMismatch nếu không khớp
        self.tls_name = tls_name  # tên cố định trong SAN, thay cho địa chỉ trong URL

    def run_forever(self) -> None:
        delay = self.min_backoff
        while not self.stop.is_set():
            connected_at = None
            try:
                if self.refresh_auth is not None:
                    self.refresh_auth()
                headers = {"Authorization": f"Bearer {self.token_provider()}"}
                tls = {"ssl": self.ssl_context} if self.ssl_context is not None else {}
                if tls and self.tls_name:
                    tls |= {"server_hostname": self.tls_name, "proxy": None}
                with self.connect_fn(self.ws_url(), additional_headers=headers, **tls) as ws:
                    if self.check_peer is not None:  # raise → thoát with → đóng kết nối, thử lại theo backoff
                        self.check_peer(ws.socket.getpeercert(binary_form=True))
                    connected_at = self.mono()
                    while not self.stop.is_set():
                        try:
                            raw = ws.recv(timeout=1.0)
                        except TimeoutError:
                            continue
                        msg = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
                        if isinstance(msg, dict) and msg.get("type") == "command":
                            self.on_command(msg)
            except DeviceRevoked:
                log.warning("Thiết bị đã bị phụ huynh gỡ (WebSocket) — dừng agent.")
                self.stop.set()
                break
            except Exception:
                if self.stop.is_set():
                    break
                # chỉ reset backoff khi kết nối đã sống >= 30 s (server nhận rồi đóng ngay → không dội server)
                if connected_at is not None and self.mono() - connected_at >= 30.0:
                    delay = self.min_backoff
                log.debug("Mất kết nối WebSocket, thử lại sau %.1f s", delay, exc_info=True)
                if self.stop.wait(delay):
                    break
                delay = min(self.max_backoff, delay * 2)

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run_forever, name="ogk-ws", daemon=True)
        t.start()
        return t
