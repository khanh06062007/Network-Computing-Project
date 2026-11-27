"""Windows Service cho OGK Agent (chạy dưới LocalSystem).

Cài/gỡ: xem scripts/install_agent.ps1. SCM khởi động `python.exe service.py` không tham số →
nhánh StartServiceCtrlDispatcher ở cuối file.
"""
if __name__ == "__main__":  # SCM chạy python.exe gốc: tự thêm venv + gốc dự án vào sys.path
    import site as _site
    import sys as _sys
    from pathlib import Path as _Path

    _root = _Path(__file__).resolve().parents[2]
    _site.addsitedir(str(_root / ".venv" / "Lib" / "site-packages"))
    _sys.path.insert(0, str(_root))

import json
import logging
import logging.handlers
import sys
import threading
from pathlib import Path

import servicemanager
import win32service
import win32serviceutil

from ogk.agent import netconfig, winsys
from ogk.agent.config import AgentSettings
from ogk.agent.dnsproxy import DnsProxy
from ogk.agent.ipc import IpcServer, ensure_tray_token
from ogk.agent.runner import build_agent, open_store


def _tray_pythonw() -> str:
    root = Path(__file__).resolve().parents[2]
    venv_pyw = root / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pyw.exists():
        return str(venv_pyw)
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return str(pyw if pyw.exists() else sys.executable)


class OGKAgentService(win32serviceutil.ServiceFramework):
    _svc_name_ = "OGKAgent"
    _svc_display_name_ = "OGK - Ho tro su dung may tinh"
    _svc_description_ = ("Đếm thời gian sử dụng và áp luật phụ huynh đặt. Minh bạch với trẻ: "
                         "biểu tượng khay luôn hiển thị khi agent chạy.")
    _exe_name_ = sys._base_executable
    _exe_args_ = f'"{__file__}"'

    def __init__(self, args):
        super().__init__(args)
        self.stop = threading.Event()

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self.stop.set()

    def SvcDoRun(self):
        settings = AgentSettings()
        settings.data.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(settings.data / "agent.log", maxBytes=1_000_000,
                                                       backupCount=3, encoding="utf-8")
        logging.basicConfig(level=logging.INFO, handlers=[handler],
                            format="%(asctime)s %(levelname)s %(name)s %(message)s")
        log = logging.getLogger("ogk.agent")
        store = open_store(settings)
        settings = AgentSettings(server_url=store.get("server_url") or settings.server_url)
        log.info("OGK Agent khởi động (server %s)", settings.server_url)

        pythonw = _tray_pythonw()
        agent = build_agent(
            settings,
            watchdog_launch=lambda: winsys.launch_in_user_session(f'"{pythonw}" -m ogk.tray'),
        )
        token = ensure_tray_token(settings.data)
        ipc_srv = IpcServer(agent.ipc, token)
        ipc_srv.start()

        saved_dns: dict[str, list[str]] | None = None
        upstream = ("1.1.1.1", 53)
        try:
            saved_dns = netconfig.current_dns()
            store.set("saved_dns", json.dumps(saved_dns, ensure_ascii=False))
            upstream = netconfig.upstream_from(saved_dns)
        except Exception:
            log.exception("Không đọc được DNS hiện tại")

        dns_v4 = DnsProxy("127.0.0.1", 53, upstream, agent.decide_dns, agent.on_dns_query)
        dns_v6: DnsProxy | None = DnsProxy("::1", 53, upstream, agent.decide_dns, agent.on_dns_query)
        dns_v4.start()
        try:
            dns_v6.start()
        except OSError as exc:
            log.warning("Không bật được proxy DNS IPv6: %s", exc)
            dns_v6 = None

        dns_changed = False
        if saved_dns is not None:
            try:
                saved_dns = netconfig.point_dns_to_localhost()
                store.set("saved_dns", json.dumps(saved_dns, ensure_ascii=False))
                dns_changed = True
            except Exception:
                log.exception("Không đổi được DNS hệ thống về localhost")

        try:
            agent.run_forever(self.stop)
        finally:
            if dns_changed and saved_dns is not None:
                try:
                    netconfig.restore_dns(saved_dns)
                except Exception:
                    log.exception("Không khôi phục được DNS hệ thống")
            if dns_v6 is not None:
                dns_v6.stop()
            dns_v4.stop()
            ipc_srv.stop()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(OGKAgentService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        win32serviceutil.HandleCommandLine(OGKAgentService)
