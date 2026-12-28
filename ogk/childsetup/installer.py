"""Cài/gỡ OGK trên máy của con (chạy bằng quyền Admin).

Nguyên tắc: lỗi ở bất kỳ bước nào cũng trả máy về như trước khi cài, và không bao giờ để DNS kẹt ở
127.0.0.1 khi không còn dịch vụ nào trả lời ở đó. Mọi tác động hệ thống đi qua `run`/`reg` để test bằng hàm giả.
"""
from __future__ import annotations

import contextlib
import ctypes
import ipaddress
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import winreg
import zipfile
from pathlib import Path

import psutil

from ogk.agent import netconfig
from ogk.common.pairing import Bundle

log = logging.getLogger("ogk.childsetup")

SVC = "OGKAgent"
SVC_KEY = rf"SYSTEM\CurrentControlSet\Services\{SVC}"
UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\OGK"
UNINSTALLER = "Go-OGK.exe"
TASK = "OGK - bat lai khi khoi dong"
STOPPED, RUNNING = 1, 4
_NOT_INSTALLED = 1060  # ERROR_SERVICE_DOES_NOT_EXIST

STEPS = (
    "Kiểm tra bộ cài",
    "Dừng bản cũ (nếu có)",
    "Chép phần mềm vào máy",
    "Bảo vệ dữ liệu của phần mềm",
    "Kết nối với máy của bố mẹ",
    "Thiết lập bộ lọc trang web",
    "Đăng ký tự chạy cùng máy",
    "Khởi động và kiểm tra lại",
)

_ENROLL_ERRORS = {  # mã thoát của `OGK.exe agent enroll`
    2: ("bundle", "Tệp ghép đôi bị hỏng hoặc không còn khớp với máy của bố mẹ. "
                  "Hãy tạo lại bộ cài trên máy của bố mẹ rồi chép sang máy này."),
    3: ("server", "Không tìm thấy máy của bố mẹ. Hãy kiểm tra: máy của bố mẹ đang bật và đang mở OGK, "
                  "hai máy dùng chung một mạng, và trên máy của bố mẹ đã bấm “Cho phép máy của con kết nối”."),
    4: ("code", "Mã ghép không đúng hoặc đã hết hạn. Hãy xem lại mã, hoặc tạo mã mới ở trang quản lý."),
    5: ("too_many", "Đã nhập sai quá nhiều lần. Hãy đợi ít phút, tạo mã mới ở trang quản lý rồi thử lại."),
}
_ENROLL_OTHER = ("other", "Chưa kết nối được với máy của bố mẹ. Hãy thử lại; nếu vẫn lỗi, hãy tạo mã mới.")


class InstallError(Exception):
    """Lỗi có thông điệp cho phụ huynh đọc."""


class EnrollError(InstallError):
    """Ghép đôi thất bại, máy đã trở về như cũ: cho nhập lại mã. kind: bundle|server|code|too_many|other."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def _system32() -> Path:
    # hỏi Windows thay vì đọc %SystemRoot%: biến môi trường của người dùng có thể bị sửa
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260)
    return Path(buf.value)


SYS32 = _system32()
_TOOLS = {
    "sc": SYS32 / "sc.exe",
    "icacls": SYS32 / "icacls.exe",
    "netsh": SYS32 / "netsh.exe",
    "schtasks": SYS32 / "schtasks.exe",
    "powershell": SYS32 / "WindowsPowerShell" / "v1.0" / "powershell.exe",
}


class _Redact(logging.Formatter):
    """Che mã ghép ở mọi dòng log, kể cả trong traceback."""

    def __init__(self, secret: str):
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        self._secret = secret

    def format(self, record):
        text = super().format(record)
        return text.replace(self._secret, "********") if self._secret else text


class Installer:
    def __init__(self, bundle_path: Path, payload_zip: Path, *, target: Path | None = None, data: Path | None = None,
                 run=subprocess.run, reg=winreg, processes=psutil.process_iter, sleep=time.sleep,
                 this_exe: Path | None = None):
        self.bundle_path, self.payload_zip = Path(bundle_path).absolute(), Path(payload_zip)
        self.target = Path(target or Path(os.environ["ProgramFiles"]) / "OGK")
        self.data = Path(data or Path(os.environ["ProgramData"]) / "OGK")
        self.this_exe = Path(this_exe or sys.executable)
        self._run, self._reg, self._processes, self._sleep = run, reg, processes, sleep
        # Các thư mục tạm nằm cạnh target (Program Files): người dùng thường không ghi được nên không tráo được tệp
        self._staging = self.target.with_name(self.target.name + ".moi")
        self._new = self._staging / "OGK"
        self._backup = self.target.with_name(self.target.name + ".cu")
        self._go = self.target.with_name(self.target.name + ".go")
        self._extracted = False

    # --- API ---

    def check_bundle(self) -> None:
        try:
            Bundle.load(self.bundle_path)
        except OSError as exc:
            raise InstallError(f"Không thấy tệp {self.bundle_path.name} nằm cạnh bộ cài. Hãy chép cả thư mục bộ cài "
                               "sang máy này (nếu là tệp nén thì giải nén trước) rồi mở lại.") from exc
        except ValueError as exc:
            raise InstallError(_ENROLL_ERRORS[2][1]) from exc

    def check_payload(self) -> None:
        """Từ chối tệp nén hỏng hoặc có đường dẫn thoát ra ngoài (zip-slip)."""
        bad = InstallError("Bộ cài bị hỏng. Hãy tạo lại bộ cài trên máy của bố mẹ rồi chép sang máy này.")
        try:
            with zipfile.ZipFile(self.payload_zip) as z:
                names = [i.orig_filename for i in z.infolist()]
        except (OSError, zipfile.BadZipFile) as exc:
            raise bad from exc
        if "OGK/OGK.exe" not in names:
            raise bad
        for name in names:
            if not name.startswith("OGK/") or "\\" in name or ":" in name or ".." in name.split("/"):
                raise bad

    def install(self, code: str, on_step=lambda i: None) -> None:
        """Cài hoặc cài đè. on_step nhận chỉ số trong STEPS. Lỗi → InstallError, máy đã được trả về như cũ."""
        with self._logging(code, create=True):
            log.info("Bắt đầu cài vào %s", self.target)
            on_step(0)
            self.check_bundle()
            self.check_payload()
            try:
                self._install(code, on_step)
            except InstallError:
                raise
            except Exception as exc:
                log.exception("Lỗi ngoài dự kiến")
                raise InstallError("Chưa cài được vì Windows báo lỗi. Hãy khởi động lại máy rồi thử lại.") from exc
            log.info("Cài xong")

    def uninstall(self, purge: bool = True) -> None:
        """Gỡ sạch; gọi lại nhiều lần không lỗi. purge: xóa cả dữ liệu đếm giờ trên máy này."""
        with self._logging():
            log.info("Bắt đầu gỡ")
            try:
                self._exec(["schtasks", "/delete", "/tn", TASK, "/f"])
                self._stop(force=True)  # dịch vụ tự trả DNS khi dừng
                self._fix_dns()
                if self._state() is not None:
                    self._sc("delete")
                self._fix_dns()  # phòng khi SCM vừa kịp bật lại dịch vụ trước lúc xóa
                netconfig.set_browser_doh_policy(False, reg=self._reg)
                self._kill_ours()
                self._delete_key()
            except InstallError:
                raise
            except Exception as exc:
                log.exception("Lỗi ngoài dự kiến")
                raise InstallError("Chưa gỡ được vì Windows báo lỗi. Hãy khởi động lại máy rồi gỡ lại.") from exc
        dirs = [self._staging, self._backup, self.target, *([self.data] if purge else [])]
        left = [str(d) for d in dirs if not self._rmtree(d)]
        if left:
            raise InstallError("Đã gỡ OGK, máy dùng bình thường, nhưng còn sót thư mục: " + ", ".join(left)
                               + ". Hãy khởi động lại máy rồi xóa thư mục này.")

    def cleanup(self) -> None:
        """Người dùng bỏ cuộc sau khi nhập sai mã: xóa bản đã giải nén sẵn."""
        if self._extracted:
            self._extracted = False
            self._rmtree(self._staging)

    def relocate(self, popen=None) -> bool:
        """Bộ gỡ đang chạy từ target thì chép ra ngoài rồi chạy tiếp từ đó (Windows không xóa được tệp đang chạy)."""
        if not self.this_exe.is_relative_to(self.target):
            return False
        self._rmtree(self._go)
        self._go.mkdir(exist_ok=True)
        copy = self._go / UNINSTALLER
        shutil.copyfile(self.this_exe, copy)
        popen = popen or (lambda cmd: subprocess.Popen(cmd, env=self._env(), cwd=SYS32))
        popen([str(copy), "--uninstall"])
        return True

    # --- cài ---

    def _install(self, code: str, on_step) -> None:
        self._recover()
        old_image, was_running = self._image_path(), self._state() not in (None, STOPPED)
        had_key = self._has_key()
        paired = registered = False
        try:
            on_step(1)
            self._stop()
            self._fix_dns()
            self._kill_ours()
            on_step(2)
            if not self._extracted:
                with zipfile.ZipFile(self.payload_zip) as z:
                    z.extractall(self._staging)
                self._extracted = True
            if self.target.exists():
                self._rename(self.target, self._backup)
            self._rename(self._new, self.target)
            on_step(3)
            self._protect_data()
            on_step(4)
            self._enroll(code)
            paired = True
            on_step(5)
            netconfig.set_browser_doh_policy(True, reg=self._reg)
            on_step(6)
            registered = True
            self._register("install" if old_image is None else "update")
            shutil.copyfile(self.this_exe, self.target / UNINSTALLER)
            self._write_key()
            on_step(7)
            self._start()
        except Exception as exc:
            log.exception("Cài lỗi, trả máy về như cũ")
            restored = self._rollback(old_image, was_running, had_key, registered)
            if isinstance(exc, EnrollError) and restored:
                raise
            self.cleanup()
            message = str(exc) if isinstance(exc, InstallError) else (
                "Chưa cài được. Hãy kiểm tra ổ đĩa còn trống ít nhất 500 MB, khởi động lại máy rồi thử lại.")
            if paired:
                message += " Mã vừa nhập đã dùng rồi, lần sau cần tạo mã mới."
            message += (" Máy này đã được trả về như trước khi cài." if restored else
                        " Có bước trả lại như cũ chưa xong: hãy khởi động lại máy rồi chạy lại bộ cài.")
            raise InstallError(message) from exc
        self._extracted = False
        self._add_task()
        self._rmtree(self._staging)
        self._rmtree(self._backup)

    def _recover(self) -> None:
        """Dọn phần dở dang của lần cài trước bị ngắt (mất điện, tắt máy)."""
        if self._backup.exists() and not self.target.exists():
            self._rename(self._backup, self.target)
        dirs = [self._backup, self._go, *([] if self._extracted else [self._staging])]
        if not all([self._rmtree(d) for d in dirs]):
            raise InstallError("Còn sót tệp của lần cài trước. Hãy khởi động lại máy rồi thử lại.")

    def _rollback(self, old_image: str | None, was_running: bool, had_key: bool, registered: bool) -> bool:
        """Trả máy về trước khi cài. Mỗi bước độc lập: một bước lỗi không chặn các bước sau."""
        def service():
            if not registered:
                return
            self._stop(force=True)
            if old_image is None:
                if self._state() is not None:
                    self._sc("delete")
            elif self._sc("config", "binPath=", old_image, "start=", "auto").returncode:
                raise InstallError("không trả lại được dịch vụ cũ")

        def dns():
            if self._state() in (None, STOPPED):  # bản cũ còn chạy thì 127.0.0.1 vẫn có người trả lời
                self._fix_dns()

        def files():
            if self._extracted and not self._new.exists() and self.target.exists():
                self._kill_ours()
                self._rename(self.target, self._new)
            if self._backup.exists() and not self.target.exists():
                self._rename(self._backup, self.target)

        def settings():
            if old_image is None:
                netconfig.set_browser_doh_policy(False, reg=self._reg)
            if not had_key:
                self._delete_key()

        def restart():
            if was_running and self._state() != RUNNING:
                self._start()

        ok = True
        for step in (service, dns, files, settings, restart, dns):
            try:
                step()
            except Exception:
                log.exception("Khôi phục lỗi ở bước %s", step.__name__)
                ok = False
        return ok

    def _protect_data(self) -> None:
        """Quyền giống scripts/install_agent.ps1: chỉ SYSTEM + Administrators; riêng tray cho Users đọc token."""
        tray = self.data / "tray"
        for folder, args in (
            (self.data, ["/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"]),
            (tray, ["/grant", "*S-1-5-32-545:(OI)(CI)RX"]),
        ):
            _drop_link(folder)
            folder.mkdir(parents=True, exist_ok=True)
            # /setowner: tài khoản của con tạo sẵn thư mục thì vẫn là chủ và tự đổi lại quyền được.
            # Không dùng /T: có thể đi theo lối tắt đặt bên trong ra ngoài thư mục này.
            for cmd in (["/setowner", "*S-1-5-32-544"], args):
                if self._exec(["icacls", str(folder), *cmd]).returncode:
                    raise InstallError("Không khóa được thư mục dữ liệu của phần mềm.")

    def _enroll(self, code: str) -> None:
        try:
            rc = self._exec([str(self.target / "OGK.exe"), "agent", "enroll", "--bundle", str(self.bundle_path),
                             "--code", code]).returncode
        except subprocess.TimeoutExpired as exc:
            raise EnrollError(*_ENROLL_OTHER) from exc
        if rc:
            raise EnrollError(*_ENROLL_ERRORS.get(rc, _ENROLL_OTHER))

    def _register(self, verb: str) -> None:
        exe = str(self.target / "OGK.exe")
        self._exec([exe, "service", "--startup", "auto", verb])
        # `OGK.exe service` luôn thoát 0: kiểm kết quả thật trong registry
        if exe.lower() not in (self._image_path() or "").lower():
            raise InstallError("Windows chưa cho đăng ký phần mềm tự chạy. Hãy khởi động lại máy rồi thử lại.")
        if self._sc("failure", "reset=", "86400", "actions=", "restart/5000/restart/5000/restart/30000").returncode:
            raise InstallError("Không đặt được chế độ tự bật lại của phần mềm.")

    # --- dịch vụ Windows ---

    def _state(self) -> int | None:
        """Mã trạng thái dịch vụ (1 dừng, 4 chạy…), None nếu chưa có. Đọc theo số vì nhãn đổi theo ngôn ngữ."""
        res = self._sc("query")
        if res.returncode == _NOT_INSTALLED:
            return None
        numbers = re.findall(r"^[^:\n]*:[ \t]+([0-9a-fA-F]+)\b", res.stdout or "", re.M)
        if res.returncode or len(numbers) < 2:
            raise InstallError("Không xem được trạng thái phần mềm trên máy này.")
        return int(numbers[1])  # dòng số thứ nhất là TYPE, thứ hai là STATE

    def _wait(self, wanted: tuple, seconds: int) -> bool:
        for _ in range(seconds):
            if self._state() in wanted:
                return True
            self._sleep(1)
        return False

    def _stop(self, force: bool = False) -> None:
        off = (None, STOPPED)
        if self._state() in off:
            return
        self._sc("stop")
        if self._wait(off, 60):
            return
        if force:  # treo: tắt tự bật lại rồi mới đóng tiến trình, kẻo SCM bật lại ngay
            self._sc("config", "start=", "disabled")
            self._kill_ours()
            if self._wait(off, 10):
                return
            self._sc("config", "start=", "auto")
        raise InstallError("Bản OGK đang chạy chưa chịu dừng. Hãy khởi động lại máy rồi thử lại.")

    def _start(self) -> None:
        self._sc("start")
        if self._wait((RUNNING,), 30):
            self._sleep(3)  # dịch vụ báo "đang chạy" trước khi nạp xong: kiểm lại để bắt trường hợp chết ngay
            if self._state() == RUNNING:
                return
        raise InstallError("Phần mềm đã chép xong nhưng không khởi động được.")

    def _add_task(self) -> None:
        """Máy khởi động quá chậm thì Windows bỏ cuộc với dịch vụ và không thử lại (lỗi 7009): bật lại sau 3 và 8 phút.

        Dịch vụ đang chạy thì lệnh start không làm gì. Tạo không được thì vẫn dùng bình thường nên chỉ ghi nhật ký.
        """
        script = (
            f"$a = New-ScheduledTaskAction -Execute '{_TOOLS['sc']}' -Argument 'start {SVC}'; "
            "$t = 3, 8 | % { $x = New-ScheduledTaskTrigger -AtStartup; $x.Delay = \"PT${_}M\"; $x }; "
            "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries; "
            f"Register-ScheduledTask -TaskName '{TASK}' -Action $a -Trigger $t -Settings $s -User SYSTEM "
            "-RunLevel Highest -Force -ErrorAction Stop | Out-Null")
        try:
            self._exec(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
        except (OSError, subprocess.SubprocessError):
            log.exception("Không tạo được tác vụ bật lại")

    def _image_path(self) -> str | None:
        try:
            with self._reg.OpenKey(self._reg.HKEY_LOCAL_MACHINE, SVC_KEY) as key:
                return self._reg.QueryValueEx(key, "ImagePath")[0]
        except FileNotFoundError:
            return None

    def _kill_ours(self) -> None:
        """Chỉ đóng tiến trình có tệp .exe nằm trong target (biểu tượng khay, dịch vụ treo)."""
        ours = [p for p in self._processes(["pid", "exe"])
                if p.info["exe"] and Path(p.info["exe"]).is_relative_to(self.target)
                and p.info["pid"] not in (os.getpid(), os.getppid())]
        for p in ours:
            with contextlib.suppress(psutil.Error):
                p.kill()
        for p in ours:
            with contextlib.suppress(psutil.Error):
                p.wait(10)

    # --- DNS ---

    def _loopback_dns(self) -> list[tuple[str, str]]:
        """[(khóa registry của card mạng, NameServer sau khi bỏ loopback)] cho mọi card đang trỏ về chính máy này."""
        reg, found = self._reg, []
        for base in netconfig._TCPIP_IFACE_PATHS:
            for guid in self._subkeys(base):
                path = rf"{base}\{guid}"
                try:
                    with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, path) as key:
                        servers = [s for s in re.split(r"[\s,]+", str(reg.QueryValueEx(key, "NameServer")[0])) if s]
                except FileNotFoundError:
                    continue
                rest = [s for s in servers if not _is_loopback(s)]
                if rest != servers:
                    found.append((path, ",".join(rest)))
        return found

    def _subkeys(self, path: str) -> list[str]:
        names = []
        with contextlib.suppress(OSError):  # hết danh sách, hoặc máy không có khóa này
            with self._reg.OpenKey(self._reg.HKEY_LOCAL_MACHINE, path) as key:
                while True:
                    names.append(self._reg.EnumKey(key, len(names)))
        return names

    def _fix_dns(self) -> None:
        """Gọi khi dịch vụ đã dừng: card nào còn trỏ về 127.0.0.1/::1 thì trả lại, không thì máy mất mạng."""
        if not self._loopback_dns():
            return
        log.warning("DNS còn trỏ về máy này, đang khôi phục")
        sources = (self._saved_dns, lambda: netconfig.current_dns(run=self._exec, reg=self._reg))
        for source in sources:
            try:
                netconfig.restore_dns(source(), run=self._exec)
            except Exception:
                log.exception("Khôi phục DNS chưa được, thử cách khác")
            if not self._loopback_dns():
                return
        reg = self._reg  # đường cuối, cũng xử lý card đang rút ra: để trống = lấy DNS tự động
        for path, rest in self._loopback_dns():
            with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, path, 0, reg.KEY_SET_VALUE) as key:
                reg.SetValueEx(key, "NameServer", 0, reg.REG_SZ, rest)

    def _saved_dns(self) -> dict[str, list[str]]:
        db = self.data / "agent.db"
        if not db.exists():
            return {}
        with contextlib.closing(sqlite3.connect(db)) as con:
            row = con.execute("SELECT value FROM kv WHERE key='saved_dns'").fetchone()
        return json.loads(row[0]) if row else {}

    # --- mục trong Settings → Apps ---

    def _has_key(self) -> bool:
        try:
            with self._reg.OpenKey(self._reg.HKEY_LOCAL_MACHINE, UNINSTALL_KEY):
                return True
        except FileNotFoundError:
            return False

    def _write_key(self) -> None:
        reg = self._reg
        with reg.CreateKeyEx(reg.HKEY_LOCAL_MACHINE, UNINSTALL_KEY, 0, reg.KEY_SET_VALUE) as key:
            for name, value in {
                "DisplayName": "OGK – Hỗ trợ sử dụng máy tính",
                "DisplayVersion": "1.0.1",
                "Publisher": "Nhóm đồ án OGK",
                "DisplayIcon": str(self.target / "OGK.exe"),
                "InstallLocation": str(self.target),
                "UninstallString": f'"{self.target / UNINSTALLER}" --uninstall',
            }.items():
                reg.SetValueEx(key, name, 0, reg.REG_SZ, value)
            for name in ("NoModify", "NoRepair"):
                reg.SetValueEx(key, name, 0, reg.REG_DWORD, 1)

    def _delete_key(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            self._reg.DeleteKey(self._reg.HKEY_LOCAL_MACHINE, UNINSTALL_KEY)

    # --- tiện ích ---

    def _env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("OGK_")}
        # PYINSTALLER_RESET_ENVIRONMENT: OGK.exe là chương trình đóng gói khác, không dùng chung thư mục giải nén
        return env | {"OGK_AGENT_DATA": str(self.data), "PYINSTALLER_RESET_ENVIRONMENT": "1"}

    def _exec(self, cmd: list[str], **kw):
        """subprocess.run không cửa sổ, công cụ Windows gọi bằng đường dẫn đầy đủ. Truyền được cho netconfig."""
        cmd = [str(_TOOLS.get(cmd[0], cmd[0])), *cmd[1:]]
        kw |= dict(capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=180,
                   stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW, cwd=SYS32, env=self._env())
        res = self._run(cmd, **kw)
        if cmd[1:2] != ["query"]:
            log.info("%s → %s %s", subprocess.list2cmdline(cmd), res.returncode,
                     ((res.stdout or "") + (res.stderr or "")).strip()[-500:])
        return res

    def _sc(self, verb: str, *args: str):
        return self._exec(["sc", verb, SVC, *args])

    def _rename(self, src: Path, dst: Path) -> None:
        for attempt in range(10):  # phần mềm diệt virus hay giữ tệp vừa giải nén vài giây
            try:
                src.rename(dst)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                self._sleep(1)

    def _rmtree(self, path: Path) -> bool:
        for _ in range(5):
            _drop_link(path)
            shutil.rmtree(path, ignore_errors=True)
            if not path.exists():
                return True
            self._sleep(1)
        log.warning("Chưa xóa được %s", path)
        return False

    @contextlib.contextmanager
    def _logging(self, secret: str = "", create: bool = False):
        root, handler = logging.getLogger("ogk"), None  # "ogk": lấy cả log của netconfig
        with contextlib.suppress(OSError):  # không ghi được nhật ký thì vẫn cài/gỡ
            _drop_link(self.data)
            if create:
                self.data.mkdir(parents=True, exist_ok=True)
            if self.data.exists():
                handler = logging.FileHandler(self.data / "install.log", encoding="utf-8")
                handler.setFormatter(_Redact(secret))
                root.addHandler(handler)
                root.setLevel(logging.INFO)
        try:
            yield
        finally:
            if handler:
                root.removeHandler(handler)
                handler.close()


def _is_loopback(server: str) -> bool:
    try:
        return ipaddress.ip_address(server.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _drop_link(path: Path) -> None:
    """Bỏ lối tắt thư mục (junction) tài khoản thường tạo sẵn để lừa bộ cài ghi/đổi quyền ở nơi khác."""
    with contextlib.suppress(FileNotFoundError):
        if os.lstat(path).st_file_attributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
            os.rmdir(path)  # chỉ xóa lối tắt, không xóa nơi nó trỏ tới


def delete_on_reboot(exe: Path) -> None:
    """Bản sao bộ gỡ không tự xóa được mình khi đang chạy: nhờ Windows xóa ở lần khởi động tới."""
    for path in (exe, exe.parent):
        ctypes.windll.kernel32.MoveFileExW(str(path), None, 4)  # MOVEFILE_DELAY_UNTIL_REBOOT
