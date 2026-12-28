"""Agent tự tìm server: chỉ tin ứng viên đúng CA + tên cố định + vân tay; chỉ dùng loopback, cổng tạm."""
import json
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from ogk.agent import discovery
from ogk.agent.tls import make_ssl_context
from ogk.common.pairing import SERVER_NAME, discovery_reply
from scripts.gen_tls import generate

real_interfaces = discovery._interfaces


@pytest.fixture(autouse=True)
def no_broadcast(monkeypatch):
    """Test không phát gói ra mạng thật."""
    monkeypatch.setattr(discovery, "_interfaces", lambda: [])


@pytest.fixture
def loopback(monkeypatch, no_broadcast):
    monkeypatch.setattr(discovery, "_interfaces", lambda: [("127.0.0.1", ["127.0.0.1"])])


@pytest.fixture
def certs(tmp_path):
    """(thư mục chứng chỉ, pin); chứng chỉ chỉ có tên cố định, KHÔNG có 127.0.0.1."""
    return tmp_path / "certs", generate(tmp_path / "certs", [SERVER_NAME])


@contextmanager
def https_server(certs: Path, *, enroll_status=201):
    """Server HTTPS giả; .url, .seen = [(đường dẫn, Authorization)]."""
    seen = []

    class H(BaseHTTPRequestHandler):
        def _reply(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.path, self.headers.get("Authorization")))
            out = json.dumps({"server_time": datetime.now(timezone.utc).isoformat(), "policy_version": 0,
                              "commands": [{"id": 1, "kind": "lock"}],
                              "device_id": 5, "child_id": 2, "access_token": "a", "refresh_token": "r"}).encode()
            self.send_response(enroll_status if self.path == "/enroll" else 200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = _reply

        def log_message(self, *a):
            pass

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certs / "server.pem", certs / "server.key")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    httpd.handle_error = lambda *a: None  # client bỏ kết nối giữa chừng là bình thường ở đây
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True, do_handshake_on_connect=False)
    httpd.url, httpd.seen = f"https://127.0.0.1:{httpd.server_address[1]}", seen
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield httpd
    finally:
        httpd.shutdown()
        httpd.server_close()


@contextmanager
def udp_responder(replies):
    """Trả lời mỗi câu hỏi tìm server bằng danh sách gói replies(query); yield cổng UDP."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))

    def loop():
        while True:
            try:
                q, addr = s.recvfrom(512)
                for r in replies(q):
                    s.sendto(r, addr)
            except ConnectionResetError:
                continue
            except OSError:
                return

    threading.Thread(target=loop, daemon=True).start()
    try:
        yield s.getsockname()[1]
    finally:
        s.close()


def dead_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"https://127.0.0.1:{s.getsockname()[1]}"


def port_of(url: str) -> int:
    return int(url.rsplit(":", 1)[1])


def _find(certs, urls, **kw):
    d, pin = certs
    return discovery.find_server(make_ssl_context(d / "ca.pem"), pin, SERVER_NAME, urls, **{"timeout": 0.6, **kw})


def test_known_url_ok_without_ip_in_cert(certs):
    with https_server(certs[0]) as srv:
        assert _find(certs, [dead_url(), srv.url]) == srv.url
        assert srv.seen == [("/health", None)]  # không gửi token khi thử


def test_nothing_found_is_none_and_bounded(certs, loopback):
    t = time.monotonic()
    assert _find(certs, [dead_url()], port=port_of(dead_url())) is None
    assert time.monotonic() - t < 3


def test_udp_reply_leads_to_server(certs, loopback):
    with https_server(certs[0]) as srv:
        with udp_responder(lambda q: [discovery_reply(q, certs[1], port_of(srv.url))]) as port:
            assert _find(certs, [], port=port) == srv.url


def test_wrong_ca_pin_or_name_ignored(certs, tmp_path):
    generate(tmp_path / "other", [SERVER_NAME])
    with https_server(tmp_path / "other") as evil:  # CA khác
        assert _find(certs, [evil.url]) is None
        assert evil.seen == []
    with https_server(certs[0]) as srv:
        ctx, errors = make_ssl_context(certs[0] / "ca.pem"), []
        assert discovery.find_server(ctx, "00" * 32, SERVER_NAME, [srv.url], timeout=0.6, errors=errors) is None
        assert [type(e).__name__ for e in errors] == ["PinMismatch"]
        assert discovery.find_server(ctx, certs[1], "ten-khac", [srv.url], timeout=0.6) is None


def test_fake_udp_answer_skipped_real_one_used(certs, tmp_path, loopback):
    generate(tmp_path / "other", [SERVER_NAME])
    with https_server(tmp_path / "other") as evil, https_server(certs[0]) as srv:
        def replies(q):  # kẻ giả biết pin (nằm trong câu hỏi) và trả lời trước
            return [b"rac", b"\xff" * 400, b"x" * 2000, discovery_reply(q, certs[1], port_of(evil.url)),
                    discovery_reply(q, certs[1], port_of(srv.url))]

        with udp_responder(replies) as port:
            assert _find(certs, [], port=port, timeout=1.5) == srv.url
        assert evil.seen == []


def test_udp_flood_does_not_spawn_unbounded_probes(certs, loopback, monkeypatch):
    tried = []

    def fake_check(ctx, pin, name, url, timeout):
        tried.append(url)
        raise OSError

    monkeypatch.setattr(discovery, "check_server", fake_check)
    with udp_responder(lambda q: [discovery_reply(q, certs[1], p) for p in range(1000, 1200)]) as port:
        assert _find(certs, [], port=port) is None
    assert 0 < len(tried) <= discovery.MAX_CANDIDATES


def test_interfaces_broadcast_targets(monkeypatch):
    def a(ip, mask, fam=socket.AF_INET):
        return NS(family=fam, address=ip, netmask=mask)

    monkeypatch.setattr(discovery.psutil, "net_if_addrs", lambda: {
        "lo": [a("127.0.0.1", "255.0.0.0")],
        "wifi": [a("fe80::1", None, socket.AF_INET6), a("192.168.1.7", "255.255.255.0")],
        "vpn": [a("10.8.0.2", None)]})
    assert real_interfaces() == [("192.168.1.7", ["255.255.255.255", "192.168.1.255"]),
                                 ("10.8.0.2", ["255.255.255.255"])]
