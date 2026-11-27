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

import logging
import logging.handlers
import sys
import threading

import servicemanager
import win32service
import win32serviceutil

from ogk.agent.config import AgentSettings
from ogk.agent.runner import build_agent, open_store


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
        store = open_store(settings)
        settings = AgentSettings(server_url=store.get("server_url") or settings.server_url)
        logging.getLogger("ogk.agent").info("OGK Agent khởi động (server %s)", settings.server_url)
        build_agent(settings).run_forever(self.stop)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(OGKAgentService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        win32serviceutil.HandleCommandLine(OGKAgentService)
