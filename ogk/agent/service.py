"""Windows Service cho OGK Agent (chạy dưới LocalSystem).

Cài/gỡ: xem scripts/install_agent.ps1. SCM khởi động `python.exe service.py` không tham số →
nhánh StartServiceCtrlDispatcher ở cuối file; bản đóng gói chạy `OGK.exe service-run`.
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
from pathlib import Path

import servicemanager
import win32service
import win32serviceutil

# Không import phần còn lại của ogk ở đây: Windows bỏ cuộc (lỗi 7009, không thử lại) nếu service chưa báo lại trong
# 30–45 giây, mà lúc máy vừa bật thì nạp httpx, pydantic… có thể lâu hơn thế. SvcDoRun mới nạp, sau khi đã báo.


def _tray_pythonw() -> str:
    root = Path(__file__).resolve().parents[2]
    venv_pyw = root / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pyw.exists():
        return str(venv_pyw)
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return str(pyw if pyw.exists() else sys.executable)


def _exe_target() -> tuple[str, str]:
    """(exe, tham số) SCM dùng để chạy service: OGK.exe đóng gói hoặc python.exe gốc + file này."""
    if getattr(sys, "frozen", False):
        return sys.executable, "service-run"
    return sys._base_executable, f'"{__file__}"'


class OGKAgentService(win32serviceutil.ServiceFramework):
    _svc_name_ = "OGKAgent"
    _svc_display_name_ = "OGK - Ho tro su dung may tinh"
    _svc_description_ = ("Đếm thời gian sử dụng và áp luật phụ huynh đặt. Minh bạch với trẻ: "
                         "biểu tượng khay luôn hiển thị khi agent chạy.")
    _exe_name_, _exe_args_ = _exe_target()

    def __init__(self, args):
        super().__init__(args)
        self.stop = threading.Event()

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self.stop.set()

    def SvcShutdown(self):
        # Windows tắt máy: dừng vòng lặp để finally khôi phục DNS gốc
        self.stop.set()

    def SvcDoRun(self):
        from ogk.agent import winsys
        from ogk.agent.config import AgentSettings
        from ogk.agent.ipc import IpcServer, ensure_tray_token
        from ogk.agent.runner import build_agent, open_store, start_dns, stop_dns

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
            watchdog_launch=lambda: winsys.launch_in_user_session(winsys.tray_cmdline(pythonw)),
        )
        token = ensure_tray_token(settings.data)
        ipc_srv = IpcServer(agent.ipc, token)
        ipc_srv.start()

        # lỗi DNS (vd. cổng 53 bận) chỉ ghi log + sự kiện; phần còn lại của agent vẫn chạy
        proxies = start_dns(agent, 53, redirect=True, strict=False)
        try:
            agent.run_forever(self.stop)
        finally:
            stop_dns(agent, proxies)
            ipc_srv.stop()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(OGKAgentService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        win32serviceutil.HandleCommandLine(OGKAgentService)
