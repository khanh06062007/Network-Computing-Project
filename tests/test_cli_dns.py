"""`OGK dns <tên miền>`: hỏi thẳng proxy DNS (nslookup -port không gửi tới cổng lạ trên một số bản Windows 11)."""
from ogk.__main__ import main
from ogk.agent.dnsfilter import DomainDecision
from ogk.agent.dnsproxy import DnsProxy


def test_dns_command_shows_blocked_answer(capsys):
    proxy = DnsProxy("127.0.0.1", 0, ("127.0.0.1", 9), lambda name: DomainDecision("block", "category", "social"))
    proxy.start()
    try:
        assert main(["dns", "facebook.com", "--port", str(proxy.port)]) == 0
    finally:
        proxy.stop()
    out = capsys.readouterr().out
    assert "facebook.com" in out and "0.0.0.0" in out


def test_dns_command_reports_no_answer(capsys):
    assert main(["dns", "example.com", "--port", "9", "--timeout", "0.3"]) == 1
    assert "Không nhận được trả lời" in capsys.readouterr().out
