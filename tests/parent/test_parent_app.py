"""Cửa sổ app phụ huynh: server giả, cửa sổ luôn ẩn, không mở trình duyệt, không đụng hệ thống thật."""
import json
import threading
import time
import tkinter as tk
from pathlib import Path

import pytest

from ogk.parent import __main__ as entry
from ogk.parent import app as ui
from ogk.parent import core


class FakeServer:
    dashboard_url = "http://localhost:8770/web/login"

    def __init__(self):
        self.running, self.error, self.stopped = False, None, 0
        self.gate = threading.Event()
        self.gate.set()
        self.paths = "PATHS"
        self.urls = ["https://192.168.1.7:8443"]

    def start(self):
        self.gate.wait(5)
        if self.error:
            raise self.error
        self.running = True

    def stop(self):
        self.running = False
        self.stopped += 1

    def addresses(self):
        return self.urls


@pytest.fixture
def world(monkeypatch):
    w = {"opened": [], "boxes": [], "fw": False, "auto": False, "folder": []}
    monkeypatch.setattr(ui.webbrowser, "open", w["opened"].append)
    monkeypatch.setattr(ui.os, "startfile", w["folder"].append)
    for box in ("showerror", "showwarning"):
        monkeypatch.setattr(ui.messagebox, box, lambda title, text, **_: w["boxes"].append(text))
    monkeypatch.setattr(core, "firewall_ok", lambda: w["fw"])
    monkeypatch.setattr(core, "autostart_enabled", lambda: w["auto"])
    monkeypatch.setattr(core, "set_autostart", lambda on: w.update(auto=on))
    monkeypatch.setattr(ui.ParentApp, "show", lambda self: w.update(shown=True))
    return w


@pytest.fixture(scope="module")
def tk_root():
    # một Tk cho cả tệp: tạo/hủy Tk liên tục trên Windows thỉnh thoảng lỗi "Can't find a usable tk.tcl"
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def app(world, tk_root):
    win = tk.Toplevel(tk_root)
    win.withdraw()
    a = ui.ParentApp(win, FakeServer())
    yield a
    if not a._closing:
        a.quit()


def pump(app, until, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not until():
        assert time.monotonic() < deadline, "chờ giao diện quá lâu"
        app.root.update()
        time.sleep(0.01)


def _fw_visible(app):
    return bool(app.fw_card.master.winfo_manager())


def test_start_opens_dashboard_without_freezing(app, world):
    app.server.gate.clear()
    app.start_server(open_page=True)
    app.root.update()
    assert app.status["text"] == "Đang khởi động…" and app.main_btn.instate(["disabled"])
    app.server.gate.set()
    pump(app, lambda: app.state == "running" and _fw_visible(app))
    assert world["opened"] == [FakeServer.dashboard_url]
    assert "192.168.1.7" in app.detail["text"]


def test_minimized_start_opens_nothing(app, world):
    app.start_server()
    pump(app, lambda: app.state == "running")
    assert not world["opened"] and "shown" not in world


def test_port_busy_then_retry(app, world):
    app.server.error = core.PortBusy(8443)
    app.start_server()
    pump(app, lambda: app.state == "failed")
    assert world["shown"] and app.main_btn["text"] == "Thử lại" and "8443" in app.detail["text"]
    assert app.kit_btn.instate(["disabled"])
    app.server.error = None
    app.main_btn.invoke()
    pump(app, lambda: app.state == "running")
    assert app.main_btn["text"] == "Mở trang quản lý"


def test_server_death_is_shown(app):
    app.start_server()
    pump(app, lambda: app.state == "running" and _fw_visible(app))
    app.server.running = False
    app._refresh()
    pump(app, lambda: app.state == "failed")


def test_firewall_card(app, world, monkeypatch):
    app.start_server()
    pump(app, lambda: _fw_visible(app))
    monkeypatch.setattr(core, "request_firewall", lambda: False)  # bấm No
    app.fw_btn.invoke()
    pump(app, lambda: world["boxes"])
    assert _fw_visible(app) and app.fw_btn.instate(["!disabled"])
    monkeypatch.setattr(core, "request_firewall", lambda: True)
    app.fw_btn.invoke()
    pump(app, lambda: not _fw_visible(app))


def test_make_kit(app, world, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(ui.filedialog, "askdirectory", lambda **_: str(tmp_path))
    monkeypatch.setattr(core, "installer_path", lambda: Path("cai.exe"))
    monkeypatch.setattr(core, "make_child_kit", lambda *a: calls.append(a) or a[0])
    app.start_server()
    pump(app, lambda: app.state == "running")
    app.kit_btn.invoke()
    pump(app, lambda: world["folder"])
    dest = tmp_path / ui.KIT_DIR
    assert calls == [(dest, "PATHS", Path("cai.exe"), ["https://192.168.1.7:8443"])]
    assert world["folder"] == [dest] and "Đã tạo xong" in app.kit_text["text"]

    monkeypatch.setattr(ui.filedialog, "askdirectory", lambda **_: str(dest))  # chọn lại chính thư mục đó
    app.kit_btn.invoke()
    pump(app, lambda: len(calls) == 2 and app.kit_btn.instate(["!disabled"]))
    assert calls[1][0] == dest

    monkeypatch.setattr(core, "make_child_kit", lambda *a: (_ for _ in ()).throw(core.DataError("Thiếu tệp")))
    app.kit_btn.invoke()
    pump(app, lambda: world["boxes"])
    assert world["boxes"] == ["Thiếu tệp"] and app.kit_btn.instate(["!disabled"])


def test_autostart_box(app, world):
    assert not app.autostart.get()  # mặc định tắt
    app.auto_box.invoke()
    assert world["auto"] is True
    app.auto_box.invoke()
    assert world["auto"] is False


def test_close_goes_to_tray_and_quit_stops_server(app):
    class Icon:
        notes, stopped = [], False

        def notify(self, *a):
            self.notes.append(a)

        def stop(self):
            self.stopped = True

    app.icon = Icon()
    app.hide()
    app.hide()
    assert len(app.icon.notes) == 1 and not app.server.stopped  # nhắc một lần, server vẫn chạy
    app.quit()
    assert app.server.stopped == 1 and app.icon.stopped


def test_no_technical_words(app):
    def texts(w):
        try:
            yield str(w["text"])
        except tk.TclError:
            pass
        for c in w.winfo_children():
            yield from texts(c)

    joined = " ".join(texts(app.root)) + ui.error_text(core.PortBusy(8443)) + ui.error_text(OSError())
    for word in ("TLS", "CA ", "port", "server", "firewall", "UAC", "HTTP", "IP "):
        assert word not in joined


def test_errors_never_leak_details():
    assert ui.error_text(core.DataError("Rõ ràng")) == "Rõ ràng"
    assert "KeyError" not in ui.error_text(KeyError("abc")) and "abc" not in ui.error_text(KeyError("abc"))


# --- điểm vào ---

def test_smoke(tmp_path, monkeypatch):
    exe = tmp_path / "CaiDat-OGK.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(core, "installer_path", lambda: exe)
    out = tmp_path / "kq.json"
    code = entry.main(["--smoke", "--smoke-out", str(out)])
    r = json.loads(out.read_text(encoding="utf-8"))
    assert (code, r["ok"]) == (0, True), r["error"]
    assert r["steps"] == ["server", "https", "web", "discovery", "kit", "window"]
    exe.unlink()
    assert entry.main(["--smoke-out", str(out)]) == 1
    assert "CaiDat-OGK.exe" in json.loads(out.read_text(encoding="utf-8"))["error"]


def test_firewall_flag(monkeypatch):
    monkeypatch.setattr(core, "apply_firewall", lambda: True)
    assert entry.main(["--firewall"]) == 0


def test_second_instance_opens_dashboard(monkeypatch):
    opened = []
    monkeypatch.setattr(entry, "acquire_single_instance", lambda name: None)
    monkeypatch.setattr(entry.webbrowser, "open", opened.append)
    monkeypatch.setattr(entry.httpx, "get", lambda *a, **k: entry.httpx.Response(200, json={"status": "ok"}))
    assert entry.main(["--minimized"]) == 0 and not opened
    assert entry.main([]) == 0
    assert opened == ["http://localhost:8770/web/login"]


def test_no_console_streams(monkeypatch):
    monkeypatch.setattr(entry.sys, "stdout", None)
    monkeypatch.setattr(entry.sys, "stderr", None)
    monkeypatch.setattr(core, "apply_firewall", lambda: False)
    assert entry.main(["--firewall"]) == 1
    assert entry.sys.stdout is not None and entry.sys.stderr is not None
