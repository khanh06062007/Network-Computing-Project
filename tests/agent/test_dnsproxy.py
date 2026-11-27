"""Kiểm thử cho ogk.agent.dnsproxy."""
import socket
from dnslib import A, QTYPE, RCODE, RR, DNSRecord
from dnslib.server import BaseResolver, DNSLogger, DNSServer

from ogk.agent.dnsfilter import DomainDecision
from ogk.agent.dnsproxy import DnsProxy


class _MockUpstreamResolver(BaseResolver):
    def __init__(self, truncate_udp: bool = False, fail: bool = False):
        self.truncate_udp = truncate_udp
        self.fail = fail
        self.calls: list[tuple[str, str, str]] = []

    def resolve(self, request, handler):
        qname = str(request.q.qname).rstrip(".").lower()
        qtype = QTYPE[request.q.qtype]
        self.calls.append((qname, qtype, handler.protocol))
        reply = request.reply()
        if self.fail:
            reply.header.rcode = RCODE.SERVFAIL
            return reply
        if self.truncate_udp and handler.protocol == "udp":
            reply.header.tc = 1
            return reply
        if request.q.qtype == QTYPE.A:
            ip = "216.239.38.120" if qname == "forcesafesearch.google.com" else "93.184.216.34"
            reply.add_answer(RR(request.q.qname, QTYPE.A, rdata=A(ip), ttl=60))
        return reply


def _start_upstream(resolver: BaseResolver, *, with_tcp: bool = False):
    logger = DNSLogger(logf=lambda s: None)
    udp = DNSServer(resolver, address="127.0.0.1", port=0, tcp=False, logger=logger)
    port = udp.server.server_address[1]
    udp.start_thread()
    tcp = None
    if with_tcp:
        tcp = DNSServer(resolver, address="127.0.0.1", port=port, tcp=True, logger=logger)
        tcp.start_thread()
    return port, udp, tcp


def _stop_server(srv):
    if srv is not None:
        srv.stop()
        srv.server.server_close()


def _query(port: int, name: str, qtype: str = "A", tcp: bool = False) -> DNSRecord:
    q = DNSRecord.question(name, qtype)
    raw = q.send("127.0.0.1", port, tcp=tcp, timeout=3.0)
    return DNSRecord.parse(raw)


def test_proxy_block_a_and_aaaa():
    seen = []

    def decide(name: str) -> DomainDecision:
        return DomainDecision("block", "category", "social", None)

    proxy = DnsProxy("127.0.0.1", 0, ("127.0.0.1", 53), decide, lambda n, d: seen.append((n, d)))
    proxy.start()
    try:
        assert proxy.port > 0
        r_a = _query(proxy.port, "facebook.com", "A")
        assert r_a.header.rcode == RCODE.NOERROR
        assert len(r_a.rr) == 1
        assert str(r_a.rr[0].rdata) == "0.0.0.0"
        assert r_a.rr[0].ttl == 10

        r_aaaa = _query(proxy.port, "facebook.com", "AAAA")
        assert r_aaaa.header.rcode == RCODE.NOERROR
        assert len(r_aaaa.rr) == 1
        assert str(r_aaaa.rr[0].rdata) == "::"
        assert r_aaaa.rr[0].ttl == 10

        # Kiểm tra TCP cũng bind cùng port và trả cùng kết quả
        r_tcp = _query(proxy.port, "facebook.com", "A", tcp=True)
        assert str(r_tcp.rr[0].rdata) == "0.0.0.0"
        assert len(seen) == 3 and seen[0][0] == "facebook.com"
    finally:
        proxy.stop()


def test_proxy_allow_forwards_and_tcp_fallback():
    resolver = _MockUpstreamResolver(truncate_udp=True)
    up_port, up_udp, up_tcp = _start_upstream(resolver, with_tcp=True)
    proxy = DnsProxy(
        "127.0.0.1",
        0,
        ("127.0.0.1", up_port),
        lambda n: DomainDecision("allow", "allowed", None, None),
        lambda n, d: None,
    )
    proxy.start()
    try:
        r = _query(proxy.port, "example.com", "A")
        assert r.header.rcode == RCODE.NOERROR
        assert str(r.rr[0].rdata) == "93.184.216.34"
        assert ("example.com", "A", "udp") in resolver.calls
        assert ("example.com", "A", "tcp") in resolver.calls
    finally:
        proxy.stop()
        _stop_server(up_tcp)
        _stop_server(up_udp)


def test_proxy_safesearch_cname_and_upstream_a():
    resolver = _MockUpstreamResolver()
    up_port, up_udp, _ = _start_upstream(resolver)
    proxy = DnsProxy(
        "127.0.0.1",
        0,
        ("127.0.0.1", up_port),
        lambda n: DomainDecision("safesearch", "safesearch", None, "forcesafesearch.google.com"),
        lambda n, d: None,
    )
    proxy.start()
    try:
        r = _query(proxy.port, "www.google.com", "A")
        assert r.header.rcode == RCODE.NOERROR
        rtypes = [QTYPE[rr.rtype] for rr in r.rr]
        assert rtypes == ["CNAME", "A"]
        assert str(r.rr[0].rdata).rstrip(".") == "forcesafesearch.google.com"
        assert r.rr[0].ttl == 60
        assert str(r.rr[1].rdata) == "216.239.38.120"
    finally:
        proxy.stop()
        _stop_server(up_udp)


def test_proxy_upstream_error_returns_servfail():
    # Lấy một port trống rồi đóng ngay để chắc chắn kết nối bị lỗi/từ chối
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    dead_port = sock.getsockname()[1]
    sock.close()

    proxy = DnsProxy(
        "127.0.0.1",
        0,
        ("127.0.0.1", dead_port),
        lambda n: DomainDecision("allow", "allowed", None, None),
        lambda n, d: None,
    )
    proxy.start()
    try:
        r = _query(proxy.port, "example.com", "A")
        assert r.header.rcode == RCODE.SERVFAIL
    finally:
        proxy.stop()
