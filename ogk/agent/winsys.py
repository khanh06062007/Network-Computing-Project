"""Lớp gói các API Windows cho agent: trạng thái khóa phiên, thời gian rảnh, khóa máy.

Lưu ý (spike 25/11): trường LastInputTime của WTSSessionInfoEx KHÔNG được cập nhật
(báo rảnh 11,8 giờ khi người dùng đang gõ), nên thời gian rảnh lấy từ GetLastInputInfo.
SessionFlags của WTSSessionInfoEx thì đúng (0 = khóa, 1 = mở).
"""
import ctypes
import logging
import os
import subprocess
import winreg
from ctypes import wintypes

import win32con
import win32process
import win32profile
import win32ts

log = logging.getLogger("ogk.agent")

_wtsapi = ctypes.WinDLL("wtsapi32")
_kernel32 = ctypes.WinDLL("kernel32")
_user32 = ctypes.WinDLL("user32")
_kernel32.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD
_kernel32.GetTickCount.restype = wintypes.DWORD

_WTS_SESSION_INFO_EX = 25
_NO_SESSION = 0xFFFFFFFF


class _Level1(ctypes.Structure):
    _fields_ = [
        ("SessionId", wintypes.ULONG), ("SessionState", ctypes.c_int), ("SessionFlags", wintypes.LONG),
        ("WinStationName", wintypes.WCHAR * 33), ("UserName", wintypes.WCHAR * 21),
        ("DomainName", wintypes.WCHAR * 18), ("LogonTime", ctypes.c_longlong),
        ("ConnectTime", ctypes.c_longlong), ("DisconnectTime", ctypes.c_longlong),
        ("LastInputTime", ctypes.c_longlong), ("CurrentTime", ctypes.c_longlong),
        ("IncomingBytes", wintypes.DWORD), ("OutgoingBytes", wintypes.DWORD),
        ("IncomingFrames", wintypes.DWORD), ("OutgoingFrames", wintypes.DWORD),
        ("IncomingCompressedBytes", wintypes.DWORD), ("OutgoingCompressedBytes", wintypes.DWORD),
    ]


class _InfoEx(ctypes.Structure):
    _fields_ = [("Level", wintypes.DWORD), ("Data", _Level1)]


class _LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _console_session() -> int:
    return _kernel32.WTSGetActiveConsoleSessionId()


def _in_session_zero() -> bool:
    return win32ts.ProcessIdToSessionId(os.getpid()) == 0


def session_locked() -> bool:
    """True nếu phiên console đang khóa, không có người dùng đăng nhập, hoặc không truy vấn được."""
    sid = _console_session()
    if sid == _NO_SESSION:
        return True
    buf, size = ctypes.c_void_p(), wintypes.DWORD()
    if not _wtsapi.WTSQuerySessionInformationW(None, sid, _WTS_SESSION_INFO_EX, ctypes.byref(buf), ctypes.byref(size)):
        return True
    try:
        info = ctypes.cast(buf, ctypes.POINTER(_InfoEx)).contents.Data
        return not info.UserName or info.SessionFlags == 0
    finally:
        _wtsapi.WTSFreeMemory(buf)


def user_idle_seconds() -> float | None:
    """Số giây từ lần nhập cuối; None khi chạy ở session 0 (GetLastInputInfo không có nghĩa ở đó)."""
    if _in_session_zero():
        return None
    lii = _LastInputInfo(ctypes.sizeof(_LastInputInfo), 0)
    if not _user32.GetLastInputInfo(ctypes.byref(lii)):
        return None
    # tick 32-bit tràn sau ~49,7 ngày
    return ((_kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0


def lock_workstation() -> None:
    if not _in_session_zero():
        _user32.LockWorkStation()
        return
    sid = _console_session()
    if sid == _NO_SESSION:
        return
    token = win32ts.WTSQueryUserToken(sid)
    try:
        env = win32profile.CreateEnvironmentBlock(token, False)
        si = win32process.STARTUPINFO()
        si.lpDesktop = "winsta0\\default"
        hproc, hthread, _, _ = win32process.CreateProcessAsUser(
            token, None, "rundll32.exe user32.dll,LockWorkStation", None, None, False,
            win32con.CREATE_NO_WINDOW | win32con.CREATE_UNICODE_ENVIRONMENT, env, None, si)
        hproc.Close()
        hthread.Close()
    finally:
        token.Close()


def tray_cmdline(pythonw: str) -> str:
    """Dòng lệnh agent dùng để chạy tray; --from-agent bỏ qua kiểm tra mutex (trẻ có thể tự giữ mutex)."""
    return f'"{pythonw}" -m ogk.tray --from-agent'


def launch_in_user_session(cmdline: str) -> int | None:
    """Khởi chạy tiến trình trong phiên người dùng đang hoạt động (hỗ trợ từ session 0). Trả PID hoặc None."""
    try:
        if not _in_session_zero():
            return subprocess.Popen(cmdline, shell=False).pid
        sid = _console_session()
        if sid == _NO_SESSION:
            return None
        token = win32ts.WTSQueryUserToken(sid)
        try:
            env = win32profile.CreateEnvironmentBlock(token, False)
            si = win32process.STARTUPINFO()
            si.lpDesktop = "winsta0\\default"
            hproc, hthread, pid, _ = win32process.CreateProcessAsUser(
                token, None, cmdline, None, None, False,
                win32con.CREATE_NO_WINDOW | win32con.CREATE_UNICODE_ENVIRONMENT, env, None, si,
            )
            hproc.Close()
            hthread.Close()
            return pid
        finally:
            token.Close()
    except Exception:
        log.exception("Không khởi chạy được tiến trình trong phiên người dùng: %s", cmdline)
        return None


def machine_fingerprint() -> str:
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                        0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
        return winreg.QueryValueEx(k, "MachineGuid")[0]
