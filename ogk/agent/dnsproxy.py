"""Proxy DNS cục bộ (UDP + TCP) dùng dnslib để lọc và áp SafeSearch."""
from __future__ import annotations

from collections.abc import Callable

from dnslib import A, AAAA, CNAME, QTYPE, RCODE, RR, DNSQuestion, DNSRecord
from dnslib.server import BaseResolver, DNSLogger, DNSServer

from ogk.agent.dnsfilter import DomainDecision

UPSTREAM_TIMEOUT_SEC = 3.0


def _servfail(request: DNSRecord) -> DNSRecord:
    reply = request.reply()
    reply.header.rcode = RCODE.SERVFAIL
    return reply


class _ProxyResolver(BaseResolver):
    def __init__(
        self,
        upstream: tuple[str, int],
        decide: Callable[[str], DomainDecision],
        on_query: Callable[[str, DomainDecision], None] | None,
    ):
        self.upstream = upstream
        self.decide = decide
        self.on_query = on_query

    def _query_upstream(self, pkt: DNSRecord) -> DNSRecord:
        host, port = self.upstream
        raw = pkt.send(host, port, tcp=False, timeout=UPSTREAM_TIMEOUT_SEC)
        reply = DNSRecord.parse(raw)
        if reply.header.tc:
            raw = pkt.send(host, port, tcp=True, timeout=UPSTREAM_TIMEOUT_SEC)
            reply = DNSRecord.parse(raw)
        return reply

    def resolve(self, request: DNSRecord, handler) -> DNSRecord:
        qname = str(request.q.qname).rstrip(".").lower()
        decision = self.decide(qname)
        if self.on_query is not None:
            self.on_query(qname, decision)

        if decision.action == "block":
            reply = request.reply()
            reply.header.rcode = RCODE.NOERROR
            if request.q.qtype == QTYPE.A:
                reply.add_answer(RR(request.q.qname, QTYPE.A, rdata=A("0.0.0.0"), ttl=10))
            elif request.q.qtype == QTYPE.AAAA:
                reply.add_answer(RR(request.q.qname, QTYPE.AAAA, rdata=AAAA("::"), ttl=10))
            return reply

        if decision.action == "safesearch" and decision.cname:
            try:
                target_q = DNSRecord(q=DNSQuestion(decision.cname, request.q.qtype, request.q.qclass))
                up_reply = self._query_upstream(target_q)
            except Exception:
                return _servfail(request)
            if up_reply.header.rcode != RCODE.NOERROR:
                return _servfail(request)
            reply = request.reply()
            reply.add_answer(RR(request.q.qname, QTYPE.CNAME, rdata=CNAME(decision.cname), ttl=60))
            for rr in up_reply.rr:
                reply.add_answer(rr)
            return reply

        try:
            up_reply = self._query_upstream(request)
            up_reply.header.id = request.header.id
            return up_reply
        except Exception:
            return _servfail(request)


class DnsProxy:
    """Máy chủ proxy DNS chạy song song UDP và TCP trên cùng cổng."""

    def __init__(
        self,
        host: str,
        port: int,
        upstream: tuple[str, int],
        decide: Callable[[str], DomainDecision],
        on_query: Callable[[str, DomainDecision], None] | None = None,
    ):
        self.host = host
        self.port = port
        self.upstream = upstream
        self._resolver = _ProxyResolver(upstream, decide, on_query)
        self._udp: DNSServer | None = None
        self._tcp: DNSServer | None = None

    def start(self) -> None:
        logger = DNSLogger(logf=lambda s: None)
        udp = DNSServer(self._resolver, address=self.host, port=self.port, tcp=False, logger=logger)
        bound_port = udp.server.server_address[1]
        try:
            tcp = DNSServer(self._resolver, address=self.host, port=bound_port, tcp=True, logger=logger)
        except Exception:
            udp.server.server_close()
            raise
        self.port = bound_port
        self._udp = udp
        self._tcp = tcp
        self._udp.start_thread()
        self._tcp.start_thread()

    def stop(self) -> None:
        for srv in (self._udp, self._tcp):
            if srv is not None:
                srv.stop()
                srv.server.server_close()
        self._udp = None
        self._tcp = None
