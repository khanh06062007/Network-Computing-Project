"""Tìm lại server trong LAN khi IP đổi: thử các địa chỉ đã biết + hỏi UDP broadcast.

Câu trả lời UDP không đáng tin (ai trong LAN cũng gửi được): chỉ trả về địa chỉ đã qua GET /health bằng TLS
đúng CA + tên cố định + vân tay; khi thử không gửi token.
"""
import ipaddress
import logging
import queue
import select
import socket
import ssl
import threading
import time

import httpx
import psutil

from ogk.agent.tls import match_pin, response_cert
from ogk.common.pairing import DISCOVERY_PORT, discovery_query, parse_discovery_reply

log = logging.getLogger("ogk.agent")

MAX_CANDIDATES = 32  # ponytail: trần chống dội gói giả; kẻ phá trong LAN có thể lấp đầy, lần tìm sau thử lại


def _interfaces() -> list[tuple[str, list[str]]]:
    """[(IPv4 của card, [địa chỉ broadcast])]."""
    out = []
    for addrs in psutil.net_if_addrs().values():
        for a in addrs:
            if a.family != socket.AF_INET or a.address.startswith("127."):
                continue
            targets = ["255.255.255.255"]
            if a.netmask:
                targets.append(str(ipaddress.ip_interface(f"{a.address}/{a.netmask}").network.broadcast_address))
            out.append((a.address, targets))
    return out


def _ask(pin: str, port: int) -> list[socket.socket]:
    """Gửi câu hỏi trên từng card; trả các socket để chờ trả lời."""
    socks = []
    for ip, targets in _interfaces():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.setblocking(False)
            s.bind((ip, 0))
            for t in targets:
                s.sendto(discovery_query(pin), (t, port))
        except OSError:  # card đang ngắt
            s.close()
            continue
        socks.append(s)
    return socks


def check_server(ctx: ssl.SSLContext, pin: str, tls_name: str, url: str, timeout: float) -> None:
    """Raise nếu `url` không phải đúng server đã ghép."""
    with httpx.Client(verify=ctx, timeout=timeout, trust_env=False) as c:
        with c.stream("GET", f"{url}/health", extensions={"sni_hostname": tls_name}) as r:
            match_pin(pin, response_cert(r))
            r.raise_for_status()


def find_server(ctx: ssl.SSLContext, pin: str, tls_name: str, urls: list[str], *, port: int = DISCOVERY_PORT,
                timeout: float = 2.0, errors: list[Exception] | None = None) -> str | None:
    """Địa chỉ đầu tiên đã kiểm đúng server, None nếu không thấy (tối đa khoảng 2 × timeout)."""
    found: queue.Queue[str] = queue.Queue()
    tried: dict[str, threading.Thread] = {}

    def probe(url: str) -> None:
        try:
            check_server(ctx, pin, tls_name, url, timeout)
            found.put(url)
        except Exception as exc:  # ứng viên sai/hỏng: bỏ qua
            log.debug("Bỏ qua %s: %s", url, exc)
            if errors is not None:
                errors.append(exc)

    def attempt(url: str) -> None:
        if url not in tried and len(tried) < MAX_CANDIDATES:
            tried[url] = threading.Thread(target=probe, args=(url,), name="ogk-find", daemon=True)
            tried[url].start()

    for u in urls:
        attempt(u)
    socks = _ask(pin, port)
    start = time.monotonic()
    try:
        while (waited := time.monotonic() - start) < timeout or (
                waited < 2 * timeout and any(t.is_alive() for t in tried.values())):
            try:
                return found.get(timeout=0.05)
            except queue.Empty:
                pass
            for s in select.select(socks, [], [], 0)[0] if socks else []:
                try:
                    data, addr = s.recvfrom(512)
                except OSError:  # gói quá dài / ICMP từ chối
                    continue
                if https_port := parse_discovery_reply(data, pin):
                    attempt(f"https://{addr[0]}:{https_port}")
        return None if found.empty() else found.get()
    finally:
        for s in socks:
            s.close()
