"""Giao diện bộ cài với Installer giả: cửa sổ thật nhưng không hiện, không cài gì."""
import subprocess
import sys
import threading
import time
import tkinter as tk

import pytest

from ogk.childsetup import __main__ as cli
from ogk.childsetup.app import FULL_HEIGHT, App, clean_code
from ogk.childsetup.installer import STEPS, EnrollError, InstallError


class FakeInstaller:
    def __init__(self, *results, bundle_error=None):
        self.results, self.codes, self.cleaned, self.uninstalled = list(results), [], 0, 0
        self.bundle_error, self.gate = bundle_error, threading.Event()
        self.gate.set()

    def check_bundle(self):
        if self.bundle_error:
            raise self.bundle_error

    def install(self, code, on_step):
        self.codes.append(code)
        assert threading.current_thread() is not threading.main_thread()
        for i in range(len(STEPS)):
            on_step(i)
        self.gate.wait(5)
        result = self.results.pop(0) if self.results else None
        if result:
            raise result

    def uninstall(self):
        self.uninstalled += 1

    def cleanup(self):
        self.cleaned += 1


@pytest.fixture
def make():
    apps = []

    def _make(installer, **kw):
        for attempt in range(5):  # Tcl thỉnh thoảng không đọc được tệp của chính nó khi pytest tạo nhiều cửa sổ
            try:
                app = App(installer, **kw)
                break
            except tk.TclError:
                if attempt == 4:
                    raise
        app.root.withdraw()
        apps.append(app)
        return app
    yield _make
    for app in apps:
        app.close()


def pump(app, until):
    end = time.monotonic() + 5
    while not until():
        assert time.monotonic() < end, "giao diện không chuyển trang"
        app.root.update()
        time.sleep(0.01)


@pytest.mark.parametrize(("typed", "code"), [
    ("abcd2345", "ABCD2345"), (" abcd-2345 ", "ABCD2345"), ("AB CD 23 45 67", "ABCD2345"),
    ("O0I1abcd", "ABCD"), ("đâABCD", "ABCD"), ("", "")])
def test_clean_code(typed, code):
    assert clean_code(typed) == code


def test_button_opens_only_with_full_code_and_enter_installs(make):
    fake = FakeInstaller()
    app = make(fake)
    assert app.primary.instate(["disabled"])
    app.code.set("abcd-234")
    app.press_primary()
    assert fake.codes == [] and app.primary.instate(["disabled"])
    app.code.set("abcd-2345")
    assert app.code.get() == "ABCD2345" and app.primary.instate(["!disabled"])
    app.press_primary()
    pump(app, lambda: app.page == "done")
    assert fake.codes == ["ABCD2345"] and app.ok


def test_vietnamese_typing_gets_a_hint(make):
    app = make(FakeInstaller())
    app.code.set("Đ")
    assert "gõ tiếng Việt" in app.note.cget("text")


@pytest.mark.parametrize("kind", ["code", "server", "too_many", "other"])
def test_enroll_error_returns_to_code_page(make, kind):
    fake = FakeInstaller(EnrollError(kind, "Mã sai rồi"))
    app = make(fake)
    app.code.set("ABCD2345")
    app.press_primary()
    pump(app, lambda: app.page == "start" and app.note.cget("text") == "Mã sai rồi")
    app.code.set("WXYZ6789")
    app.press_primary()
    pump(app, lambda: app.page == "done")
    assert fake.codes == ["ABCD2345", "WXYZ6789"]


@pytest.mark.parametrize("error", [InstallError("Không chép được"), EnrollError("bundle", "Tệp hỏng")])
def test_other_errors_show_error_page(make, error):
    app = make(FakeInstaller(error))
    app.code.set("ABCD2345")
    app.press_primary()
    pump(app, lambda: app.page == "error")
    assert not app.ok


def test_unexpected_exception_does_not_freeze_the_window(make):
    app = make(FakeInstaller(RuntimeError("lạ")))
    app.code.set("ABCD2345")
    app.press_primary()
    pump(app, lambda: app.page == "error")


def test_cannot_close_while_installing(make):
    fake = FakeInstaller()
    fake.gate.clear()
    app = make(fake)
    app.code.set("ABCD2345")
    app.press_primary()
    pump(app, lambda: app.page == "work")
    app.request_close()
    assert app.root.winfo_exists()
    fake.gate.set()
    pump(app, lambda: app.page == "done")


def test_missing_bundle_is_reported_before_asking_for_code(make):
    app = make(FakeInstaller(bundle_error=InstallError("Không thấy tệp")))
    assert app.page == "error"


def test_uninstall_asks_first(make):
    fake = FakeInstaller(bundle_error=InstallError("không liên quan khi gỡ"))
    app = make(fake, uninstall=True)
    assert app.page == "ask" and fake.uninstalled == 0
    app.press_primary()
    pump(app, lambda: app.page == "done")
    assert fake.uninstalled == 1


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
def test_fits_common_screens(make, scale):
    """Màn hình 1366x768 ở 100% và 1920x1080 ở 125–150%, trừ thanh tác vụ và thanh tiêu đề."""
    app = make(FakeInstaller(), scale=scale)
    app.show_start("Mã ghép không đúng hoặc đã hết hạn. Hãy xem lại mã, hoặc tạo mã mới ở trang quản lý.")
    app.root.update_idletasks()
    assert app.root.winfo_reqheight() <= FULL_HEIGHT * scale * 1.02
    limit = 768 if scale == 1.0 else 1080
    assert app.root.winfo_reqheight() <= limit - 80 * scale


def test_smoke_writes_result(tmp_path, monkeypatch):
    out = tmp_path / "ketqua.txt"
    monkeypatch.setattr(cli, "payload_zip", lambda: tmp_path / "khong-co.zip")
    assert cli.main(["--smoke-out", str(out)]) == 1
    assert out.read_text(encoding="utf-8").startswith("LỖI")
    import zipfile
    with zipfile.ZipFile(tmp_path / "ogk.zip", "w") as z:
        z.writestr("OGK/OGK.exe", "x")
    monkeypatch.setattr(cli, "payload_zip", lambda: tmp_path / "ogk.zip")
    for _ in range(5):  # cùng lỗi Tcl thoáng qua như ở `make`
        rc, result = cli.main(["--smoke-out", str(out)]), out.read_text(encoding="utf-8")
        if "TclError" not in result:
            break
    assert (rc, result) == (0, "OK")


def test_refuses_to_run_without_admin(monkeypatch):
    shown = []
    monkeypatch.setattr(cli, "_is_admin", lambda: False)
    monkeypatch.setattr(cli, "_message", shown.append)
    assert cli.main([]) == 1 and "Yes" in shown[0]


def test_stays_light():
    code = ("import sys, ogk.childsetup.__main__, ogk.childsetup.app; "
            "bad = {'ogk.server', 'ogk.agent.runner', 'fastapi', 'sqlalchemy', 'pydantic', 'httpx'} & set(sys.modules); "
            "sys.exit(str(bad) if bad else 0)")
    subprocess.run([sys.executable, "-c", code], check=True)
