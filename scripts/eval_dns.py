"""Đánh giá tỷ lệ chặn và dương tính giả của bộ lọc DNS với chính sách mặc định."""
from __future__ import annotations

import sys
from pathlib import Path

from dnslib import A, QTYPE, RR, DNSRecord
from dnslib.server import BaseResolver, DNSLogger, DNSServer

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ogk.agent.dnsfilter import CategoryDB, decide_domain
from ogk.agent.dnsproxy import DnsProxy
from ogk.common.policy import default_policy_body


class _MockUpstream(BaseResolver):
    def resolve(self, request, handler):
        reply = request.reply()
        if request.q.qtype == QTYPE.A:
            reply.add_answer(RR(request.q.qname, QTYPE.A, rdata=A("93.184.216.34"), ttl=60))
        return reply


def _load_domains(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> int:
    cats = CategoryDB.load(ROOT / "data" / "categories.csv")
    policy = default_policy_body()
    block_list = _load_domains(ROOT / "data" / "test_domains" / "block_expected.txt")
    edu_list = _load_domains(ROOT / "data" / "test_domains" / "education.txt")

    logger = DNSLogger(logf=lambda s: None)
    upstream = DNSServer(_MockUpstream(), address="127.0.0.1", port=0, tcp=False, logger=logger)
    up_port = upstream.server.server_address[1]
    upstream.start_thread()

    proxy = DnsProxy(
        "127.0.0.1",
        0,
        ("127.0.0.1", up_port),
        lambda name: decide_domain(name, policy, cats, set()),
        lambda name, dec: None,
    )
    proxy.start()
    try:
        blocked = 0
        for d in block_list:
            resp = DNSRecord.parse(DNSRecord.question(d, "A").send("127.0.0.1", proxy.port, timeout=3.0))
            if resp.rr and str(resp.rr[0].rdata) == "0.0.0.0":
                blocked += 1

        false_pos = 0
        for d in edu_list:
            resp = DNSRecord.parse(DNSRecord.question(d, "A").send("127.0.0.1", proxy.port, timeout=3.0))
            if not resp.rr or str(resp.rr[0].rdata) == "0.0.0.0":
                false_pos += 1
    finally:
        proxy.stop()
        upstream.stop()
        upstream.server.server_close()

    rate = (blocked / len(block_list)) * 100.0 if block_list else 0.0
    print(f"Tỷ lệ chặn: {blocked}/{len(block_list)} ({rate:.1f}%)")
    print(f"Dương tính giả (giáo dục): {false_pos}/{len(edu_list)}")
    return 0 if rate >= 95.0 and false_pos == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
