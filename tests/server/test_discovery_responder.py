"""Trả lời câu hỏi tìm server trong mạng nhà (cổng tạm, chỉ loopback)."""
import socket

import pytest

from ogk.common.pairing import discovery_query, parse_discovery_reply
from ogk.server.discovery import DiscoveryResponder

PIN = "ab" * 32


@pytest.fixture
def responder():
    r = DiscoveryResponder(PIN, 8443, host="127.0.0.1", port=0)
    r.start()
    yield r
    r.stop()


def _ask(port, data, timeout=5.0):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        s.sendto(data, ("127.0.0.1", port))
        return s.recvfrom(1024)[0]


def test_replies_to_known_pin(responder):
    assert parse_discovery_reply(_ask(responder.port, discovery_query(PIN)), PIN) == 8443


def test_silent_for_wrong_pin(responder):
    with pytest.raises(TimeoutError):
        _ask(responder.port, discovery_query("cd" * 32), timeout=0.3)


def test_survives_garbage(responder):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for junk in (b"", b"\xff\x00rac", b"x" * 9000):  # 9000 byte: lớn hơn bộ đệm, Windows báo lỗi WSAEMSGSIZE
            s.sendto(junk, ("127.0.0.1", responder.port))
        s.sendto(discovery_query(PIN), ("127.0.0.1", responder.port))
    # người hỏi đã đóng cổng: Windows báo WSAECONNRESET ở lần nhận kế tiếp
    assert parse_discovery_reply(_ask(responder.port, discovery_query(PIN)), PIN) == 8443


def test_stop_releases_port_and_busy_port_raises(responder):
    with pytest.raises(OSError):
        DiscoveryResponder(PIN, 8443, host="127.0.0.1", port=responder.port).start()
    responder.stop()
    again = DiscoveryResponder(PIN, 8443, host="127.0.0.1", port=responder.port)
    again.start()
    again.stop()
