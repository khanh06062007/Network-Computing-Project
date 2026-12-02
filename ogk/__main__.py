"""Điểm vào chung: `python -m ogk <lệnh>` hoặc `OGK.exe <lệnh>`."""
import sys

USAGE = """Cách dùng: OGK <lệnh> [tham số]

  demo [--reset] [--no-browser] [--no-tray] [--once]   thử nhanh trên máy này (an toàn)
  server [--host H] [--port P] [--tls-dir D] [--no-tls]  chạy server
  agent enroll|run|status ...                            agent (xem: agent --help)
  tray [--from-agent]                                    biểu tượng khay cho trẻ
  service install|start|stop|remove ...                  Windows Service (cần Admin)
  dns <tên miền> [--port 5399] [--server 127.0.0.1]      hỏi thử proxy DNS (mặc định proxy của demo)

Không có tham số (nhấp đúp OGK.exe) = demo."""


def _dns(rest: list[str]) -> int:
    """Hỏi proxy DNS và in câu trả lời — thay `nslookup -port=`, vốn không gửi tới cổng lạ trên một số bản Windows."""
    import argparse

    from dnslib import QTYPE, RCODE, DNSRecord

    p = argparse.ArgumentParser(prog="OGK dns")
    p.add_argument("name")
    p.add_argument("--port", type=int, default=5399, help="5399 = demo; 53 = agent cài thật")
    p.add_argument("--server", default="127.0.0.1")
    p.add_argument("--timeout", type=float, default=5.0)
    a = p.parse_args(rest)
    try:
        raw = DNSRecord.question(a.name).send(a.server, a.port, timeout=a.timeout, ipv6=":" in a.server)
    except OSError:
        print(f"{a.name}: Không nhận được trả lời từ {a.server}:{a.port} (proxy DNS đang chạy chưa?)")
        return 1
    reply = DNSRecord.parse(raw)
    answers = ", ".join(f"{QTYPE[rr.rtype]} {str(rr.rdata).rstrip('.')}" for rr in reply.rr)
    print(f"{a.name} → {answers or RCODE[reply.header.rcode]}")
    return 0


def main(argv=None) -> int:
    for f in (sys.stdout, sys.stderr):  # tiếng Việt khi console/ống dẫn dùng cp1252
        if f:  # pythonw (tray) không có stdout/stderr
            f.reconfigure(encoding="utf-8")
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:2] == ["-m", "ogk.tray"]:  # agent đóng gói tự chạy tray bằng `OGK.exe -m ogk.tray --from-agent`
        argv = ["tray", *argv[2:]]
    cmd, rest = (argv[0], argv[1:]) if argv else ("demo", [])
    if cmd == "demo":
        from ogk.demo import main as demo
        return demo(rest)
    if cmd == "server":
        from ogk.server.__main__ import main as server
        server(rest)
        return 0
    if cmd == "agent":
        from ogk.agent.__main__ import main as agent
        return agent(rest)
    if cmd == "tray":
        from ogk.tray.__main__ import main as tray
        tray(rest)
        return 0
    if cmd == "service":
        import win32serviceutil

        from ogk.agent.service import OGKAgentService
        win32serviceutil.HandleCommandLine(OGKAgentService, argv=["OGK service", *rest])
        return 0
    if cmd == "dns":
        return _dns(rest)
    if cmd == "service-run":  # SCM gọi OGK.exe service-run (bản đóng gói)
        import servicemanager

        from ogk.agent.service import OGKAgentService
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(OGKAgentService)
        servicemanager.StartServiceCtrlDispatcher()
        return 0
    print(USAGE)
    return 0 if cmd in ("-h", "--help", "help") else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        if len(sys.argv) > 1 or not getattr(sys, "frozen", False):
            raise
        import traceback  # nhấp đúp: giữ cửa sổ để người thử đọc được lỗi
        traceback.print_exc()
        input("Nhấn Enter để đóng…")
