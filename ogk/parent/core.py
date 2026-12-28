"""Lõi app phụ huynh: khóa và bí mật, server hai cổng, bộ cài cho máy của con, tường lửa, tự chạy."""
import asyncio
import ctypes
import hashlib
import json
import logging
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import winreg
from base64 import b64encode
from dataclasses import dataclass
from pathlib import Path

import psutil
import uvicorn
import win32api
import win32crypt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ogk.common.pairing import BUNDLE_FILE, DISCOVERY_PORT, SERVER_NAME, SERVER_PORT, Bundle
from ogk.server import tlsgen
from ogk.server.discovery import DiscoveryResponder

log = logging.getLogger("ogk.parent")

WEB_PORT = 8770
INSTALLER_FILE = "CaiDat-OGK.exe"
GUIDE_FILE = "HUONG-DAN.txt"
FIREWALL_RULE = "OGK Phu huynh"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "OGK-PhuHuynh"
_FW_KEY = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"
_ROOT = Path(__file__).resolve().parents[2]
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class DataError(Exception):
    """Lỗi có thông điệp hiện thẳng cho phụ huynh."""


class PortBusy(Exception):
    def __init__(self, port: int):
        super().__init__(f"cổng {port} đang bận")
        self.port = port


@dataclass(frozen=True)
class ParentPaths:
    root: Path

    @property
    def signing_key(self) -> Path:
        return self.root / "policy_signing.pem"

    @property
    def signing_pub(self) -> Path:
        return self.root / "policy_signing.pub.pem"

    @property
    def tls_dir(self) -> Path:
        return self.root / "tls"

    @property
    def ca_cert(self) -> Path:
        return self.tls_dir / "ca.pem"

    @property
    def server_cert(self) -> Path:
        return self.tls_dir / "server.pem"

    @property
    def server_key(self) -> Path:
        return self.tls_dir / "server.key"

    @property
    def secrets(self) -> Path:
        return self.root / "secrets.dpapi"

    @property
    def db(self) -> Path:
        return self.root / "ogk.db"


# --- khóa và bí mật ---

def data_dir() -> Path:
    override = os.environ.get("OGK_PARENT_DATA")
    return Path(override) if override else Path(os.environ["LOCALAPPDATA"]) / "OGK-PhuHuynh"


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def prepare(d: Path) -> ParentPaths:
    """Tạo những gì còn thiếu; chạy lại bao nhiêu lần cũng được, không đổi khóa đã có."""
    paths = ParentPaths(Path(d))
    paths.root.mkdir(parents=True, exist_ok=True)

    if not paths.secrets.exists():
        if paths.db.exists():  # khóa mới sẽ không đọc được dữ liệu cũ
            raise DataError(f"Thiếu tệp {paths.secrets.name} trong thư mục dữ liệu {paths.root}. "
                            "Hãy chép lại tệp này từ bản sao lưu.")
        raw = json.dumps({"jwt_secret": secrets.token_urlsafe(48),
                          "data_key": b64encode(secrets.token_bytes(32)).decode()}).encode()
        # DPAPI phạm vi người dùng: tài khoản Windows khác không mở được
        _write_atomic(paths.secrets, win32crypt.CryptProtectData(
            raw, "OGK phu huynh", None, None, None, _CRYPTPROTECT_UI_FORBIDDEN))

    if not paths.signing_key.exists():
        if paths.signing_pub.exists():  # đã từng ghép máy của con với khóa này
            raise DataError(f"Thiếu tệp {paths.signing_key.name} trong thư mục dữ liệu {paths.root}. "
                            "Hãy chép lại tệp này từ bản sao lưu.")
        _write_atomic(paths.signing_key, Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    if not paths.signing_pub.exists():
        key = serialization.load_pem_private_key(paths.signing_key.read_bytes(), None)
        _write_atomic(paths.signing_pub, key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))

    if not paths.tls_dir.exists():
        tmp = paths.root / "tls.tmp"  # làm xong mới đổi tên: thư mục tls hoặc chưa có, hoặc đã đủ
        shutil.rmtree(tmp, ignore_errors=True)
        tlsgen.generate(tmp, [SERVER_NAME, "localhost", "127.0.0.1"])
        (tmp / "ca.key").unlink()  # máy của con ghim đúng chứng chỉ này nên CA không cần ký thêm gì nữa
        os.replace(tmp, paths.tls_dir)
    for f in (paths.ca_cert, paths.server_cert, paths.server_key):
        if not f.exists():
            raise DataError(f"Thiếu tệp {f.name} trong thư mục {paths.tls_dir}. Hãy chép lại tệp này từ bản sao lưu.")
    return paths


def load_secrets(paths: ParentPaths) -> dict:
    try:
        raw = win32crypt.CryptUnprotectData(paths.secrets.read_bytes(), None, None, None, _CRYPTPROTECT_UI_FORBIDDEN)[1]
        return json.loads(raw)
    except (win32crypt.error, ValueError) as exc:
        raise DataError("Không mở được dữ liệu đã lưu. Dữ liệu này chỉ dùng được với đúng tài khoản Windows "
                        "đã tạo ra nó.") from exc


def server_pin(paths: ParentPaths) -> str:
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(paths.server_cert.read_text(encoding="ascii"))).hexdigest()


# --- địa chỉ trong mạng nhà ---

def _default_ip() -> str | None:
    """IPv4 của đường mạng mặc định; connect UDP chỉ tra bảng định tuyến, không gửi gói nào."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return None


def lan_urls(port: int) -> list[str]:
    stats = psutil.net_if_stats()
    ips = [a.address for name, addrs in psutil.net_if_addrs().items() if name in stats and stats[name].isup
           for a in addrs if a.family == socket.AF_INET and not a.address.startswith(("127.", "169.254."))]
    first = _default_ip()
    return [f"https://{ip}:{port}" for ip in sorted(ips, key=lambda ip: ip != first)]


# --- server ---

def _listen(family: int, host: str, port: int) -> socket.socket:
    s = socket.socket(family, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # chương trình khác không chen vào cùng cổng
        s.bind((host, port))
        s.listen(128)
    except OSError:
        s.close()
        raise
    return s


class ParentServer:
    """Một ứng dụng, hai lối vào: HTTPS cho máy của con trong mạng nhà, HTTP chỉ loopback cho trình duyệt máy này."""

    def __init__(self, d: Path, *, port: int = SERVER_PORT, web_port: int = WEB_PORT,
                 discovery_port: int = DISCOVERY_PORT, host: str = "0.0.0.0"):
        self._dir, self._host = Path(d), host  # tự kiểm tra dùng 127.0.0.1 để Windows không hỏi tường lửa
        self.port, self.web_port, self.discovery_port = port, web_port, discovery_port
        self.paths: ParentPaths | None = None
        self.web_sockets: list[socket.socket] = []
        self._servers: list[uvicorn.Server] = []
        self._thread: threading.Thread | None = None
        self._discovery: DiscoveryResponder | None = None
        self._engine = None
        self._error: BaseException | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def dashboard_url(self) -> str:
        # "localhost" chứ không phải 127.0.0.1: trình duyệt chỉ nhận cookie Secure qua HTTP ở localhost
        return f"http://localhost:{self.web_port}/web/login"

    def addresses(self) -> list[str]:
        return lan_urls(self.port)

    def start(self) -> None:
        from ogk.server.__main__ import _tls12_min
        from ogk.server.config import Settings
        from ogk.server.main import create_app

        paths = prepare(self._dir)
        socks: list[socket.socket] = []
        try:
            socks.append(self._bind(socket.AF_INET, self._host, "port"))
            self.web_sockets = [self._bind(socket.AF_INET, "127.0.0.1", "web_port")]
            socks += self.web_sockets
            if socket.has_ipv6:
                v6 = self._bind(socket.AF_INET6, "::1", "web_port")  # trình duyệt có thể thử ::1 trước
                if v6:
                    self.web_sockets.append(v6)
                    socks.append(v6)
            self._discovery = DiscoveryResponder(server_pin(paths), self.port, host=self._host, port=self.discovery_port)
            try:
                self._discovery.start()
            except OSError as exc:
                raise PortBusy(self.discovery_port) from exc
            self.discovery_port = self._discovery.port

            app = create_app(Settings(_env_file=None, db_url=f"sqlite:///{paths.db.as_posix()}", cookie_secure=True,
                                      signing_key_path=str(paths.signing_key), **load_secrets(paths)))
            self._engine = app.state.sessionmaker.kw["bind"]
            # log_config=None: bản đóng gói không có stdout/stderr. Không ghi từng request (URL có thể chứa token).
            common = {"log_config": None, "log_level": "warning", "access_log": False, "timeout_graceful_shutdown": 3}
            lan = uvicorn.Server(uvicorn.Config(
                app, ssl_certfile=str(paths.server_cert), ssl_keyfile=str(paths.server_key),
                ssl_context_factory=_tls12_min, **common))
            web = uvicorn.Server(uvicorn.Config(app, lifespan="off", **common))
            self._servers = [lan, web]
            self._error = None
            self._thread = threading.Thread(target=self._run, args=([socks[0]], self.web_sockets),
                                            name="ogk-server", daemon=True)
            self._thread.start()
            deadline = time.monotonic() + 30
            while not all(s.started for s in self._servers):
                if not self._thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("server không khởi động được") from self._error
                time.sleep(0.02)
        except BaseException:
            self.stop()
            for s in socks:
                s.close()
            raise
        self.paths = paths
        log.info("Server đang chạy, cổng %s và %s", self.port, self.web_port)

    def _bind(self, family: int, host: str, attr: str) -> socket.socket | None:
        port = getattr(self, attr)
        try:
            sock = _listen(family, host, port)
        except OSError as exc:
            if family == socket.AF_INET6 and exc.winerror not in (10048, 10013):  # máy tắt IPv6
                return None
            raise PortBusy(port) from exc
        setattr(self, attr, sock.getsockname()[1])
        return sock

    def _run(self, lan_socks, web_socks) -> None:
        async def serve():
            await asyncio.gather(self._servers[0].serve(lan_socks), self._servers[1].serve(web_socks))

        try:
            # Vòng lặp Selector: Proactor của Python 3.11 đóng luôn cổng nghe khi một máy ngắt giữa lúc kết nối
            with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                runner.run(serve())
        except BaseException as exc:  # gồm cả SystemExit của uvicorn
            self._error = exc
            log.exception("Server dừng vì lỗi")

    def stop(self) -> None:
        if self._discovery is not None:
            self._discovery.stop()
            self._discovery = None
        for s in self._servers:
            s.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
        self._servers = []
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None


# --- bộ cài cho máy của con ---

GUIDE = """\
OGK - CÀI ĐẶT TRÊN MÁY TÍNH CỦA CON
===================================

TRƯỚC KHI CÀI
- Hãy nói với con: phần mềm này đếm giờ dùng máy và chặn theo luật bố mẹ đặt,
  không đọc tin nhắn. Biểu tượng OGK luôn hiện ở góc màn hình của con.
- Tài khoản Windows của con nên là loại Standard (tài khoản thường).
  Xem tại: Settings > Accounts > Other users (hoặc Family).
  Bố mẹ giữ mật khẩu của tài khoản quản trị (Administrator).
- Máy của bố mẹ đang mở OGK và hai máy dùng chung mạng ở nhà.

CÁCH CÀI
1. Chép cả thư mục này sang máy của con (dùng USB). Luôn để 3 tệp cạnh nhau.
2. Trên máy của bố mẹ: mở trang quản lý, vào trang của con, bấm
   "Tạo mã ghép 8 ký tự". Mã chỉ dùng được 1 lần và hết hạn sau 10 phút.
3. Trên máy của con: nhấp đúp tệp CaiDat-OGK.exe, chọn Yes khi Windows hỏi.
4. Nhập mã 8 ký tự rồi bấm "Cài đặt". Chờ đến khi hiện thông báo đã xong.

NẾU WINDOWS CẢNH BÁO "NHÀ PHÁT HÀNH KHÔNG XÁC ĐỊNH"
Cảnh báo này xuất hiện vì phần mềm chưa mua chữ ký số.
Chỉ chạy tiếp nếu tệp này do chính bạn tạo ra từ ứng dụng OGK trên máy mình:
bấm "More info" rồi "Run anyway". Nếu nhận tệp từ người khác thì đừng chạy.

NẾU KHÔNG TÌM THẤY MÁY CỦA BỐ MẸ
- Kiểm tra máy của bố mẹ đang bật và cửa sổ OGK báo "Đang hoạt động".
- Trong cửa sổ đó, nếu có nút "Cho phép máy của con kết nối" thì hãy bấm.
- Kiểm tra hai máy cùng một mạng Wi-Fi (không dùng mạng dành cho khách).

GỠ BỎ
Trên máy của con: Settings > Apps, tìm OGK rồi chọn Uninstall.
"""


def installer_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "child" / INSTALLER_FILE
    return _ROOT / "dist" / INSTALLER_FILE


def make_child_kit(dest: Path, paths: ParentPaths, installer: Path, urls: list[str]) -> Path:
    """Ghi bộ cài vào thư mục `dest` (ghi đè bộ cũ)."""
    if not Path(installer).is_file():
        raise DataError(f"Không tìm thấy tệp {INSTALLER_FILE} đi kèm. Hãy tải lại ứng dụng OGK đầy đủ.")
    if not urls:
        raise DataError("Máy này chưa nối mạng. Hãy kết nối mạng ở nhà rồi thử lại.")
    # Bundle tự từ chối nếu lẫn khóa bí mật: kiểm trước khi ghi bất cứ tệp nào
    bundle = Bundle(urls=urls, pin=server_pin(paths), ca_pem=paths.ca_cert.read_text(encoding="ascii"),
                    pubkey_pem=paths.signing_pub.read_text(encoding="ascii"))
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    tmp = dest / (INSTALLER_FILE + ".tmp")
    try:
        shutil.copyfile(installer, tmp)
        os.replace(tmp, dest / INSTALLER_FILE)
    finally:
        tmp.unlink(missing_ok=True)
    bundle.save(dest / BUNDLE_FILE)
    (dest / GUIDE_FILE).write_text(GUIDE, encoding="utf-8-sig", newline="\r\n")
    return dest


# --- tường lửa ---

def firewall_command() -> list[list[str]]:
    """Các lệnh cần quyền quản trị; chỉ cho máy trong cùng mạng nhà, không mở ra Internet."""
    fw = [str(Path(win32api.GetSystemDirectory()) / "netsh.exe"), "advfirewall", "firewall"]
    cmds = [[*fw, "delete", "rule", f"name={FIREWALL_RULE}"]]
    if getattr(sys, "frozen", False):  # xóa luật chặn Windows tạo khi người dùng bấm Cancel ở bảng hỏi
        cmds.append([*fw, "delete", "rule", "name=all", "dir=in", f"program={sys.executable}"])
    for proto, port in (("TCP", SERVER_PORT), ("UDP", DISCOVERY_PORT)):
        cmds.append([*fw, "add", "rule", f"name={FIREWALL_RULE}", "dir=in", "action=allow", f"protocol={proto}",
                     f"localport={port}", "remoteip=localsubnet", "profile=any"])
    return cmds


def _firewall_rules() -> list[str]:
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _FW_KEY) as k:
        return [winreg.EnumValue(k, i)[1] for i in range(winreg.QueryInfoKey(k)[1])]


def firewall_ok(rules: list[str] | None = None, exe: str | None = None) -> bool:
    """Đọc luật từ registry (không cần quyền quản trị, không phụ thuộc ngôn ngữ Windows như netsh)."""
    try:
        rules = _firewall_rules() if rules is None else rules
    except OSError:
        return False
    exe = (exe or sys.executable).lower()
    missing = {("6", str(SERVER_PORT)), ("17", str(DISCOVERY_PORT))}
    for rule in rules:
        f = dict(p.split("=", 1) for p in rule.split("|") if "=" in p)
        if f.get("Active") != "TRUE" or f.get("Dir") != "In":
            continue
        if f.get("Action") == "Block" and f.get("App", "").lower() == exe:
            return False  # luật chặn luôn thắng luật cho phép
        if f.get("Action") == "Allow" and f.get("Name") == FIREWALL_RULE:
            missing.discard((f.get("Protocol"), f.get("LPort")))
    return not missing


def apply_firewall(run=subprocess.run) -> bool:
    """Chạy trong tiến trình đã nâng quyền (--firewall)."""
    ok = True
    for cmd in firewall_command():
        r = run(cmd, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        ok = ok and (r.returncode == 0 or "delete" in cmd)  # chưa có luật cũ để xóa cũng trả 1
    return ok


def _self_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return [str(pyw if pyw.exists() else sys.executable), "-m", "ogk.parent"]


def _shell_execute(verb: str, exe: str, params: str) -> int:
    cwd = None if getattr(sys, "frozen", False) else str(_ROOT)
    fn = ctypes.windll.shell32.ShellExecuteW
    fn.restype = ctypes.c_ssize_t
    return fn(None, verb, exe, params, cwd, 0)


def request_firewall(shell=_shell_execute, ok=firewall_ok, timeout: float = 40) -> bool:
    """Tự gọi lại với quyền quản trị (Windows hỏi Yes/No). Chỉ gọi khi người dùng bấm nút."""
    exe, *args = _self_command()
    if shell("runas", exe, subprocess.list2cmdline([*args, "--firewall"])) <= 32:
        return False
    deadline = time.monotonic() + timeout
    while not ok():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.3)
    return True


# --- tự chạy khi đăng nhập Windows ---

def _autostart_value() -> str:
    exe, *args = _self_command()
    return " ".join([f'"{exe}"', *args, "--minimized"])


def autostart_enabled(reg=winreg) -> bool:
    try:
        with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, _RUN_KEY, 0, reg.KEY_READ) as k:
            return reg.QueryValueEx(k, _RUN_NAME)[0] == _autostart_value()
    except OSError:
        return False


def set_autostart(on: bool, reg=winreg) -> None:
    with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, _RUN_KEY, 0, reg.KEY_SET_VALUE) as k:
        if on:
            reg.SetValueEx(k, _RUN_NAME, 0, reg.REG_SZ, _autostart_value())
            return
        try:
            reg.DeleteValue(k, _RUN_NAME)
        except FileNotFoundError:
            pass
