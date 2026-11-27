"""Mã hóa trường nhạy cảm bằng AES-GCM (F5). Khóa từ OGK_DATA_KEY hoặc DPAPI, không hardcode."""
import base64
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Text, TypeDecorator

_PREFIX = "v1:"
_IS_WINDOWS = sys.platform == "win32"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_CRYPTPROTECT_LOCAL_MACHINE = 0x4
# ponytail: một khóa toàn cục cho cả tiến trình; đổi khóa (rotation) thì thêm tiền tố v2 + khóa thứ hai
_key: bytes | None = None


def set_key(key: bytes) -> None:
    global _key
    if len(key) != 32:
        raise ValueError("khóa dữ liệu phải dài 32 byte")
    _key = key


def load_data_key(settings) -> bytes:
    if settings.data_key:
        key = base64.b64decode(settings.data_key, validate=True)
        if len(key) != 32:
            raise ValueError("OGK_DATA_KEY phải là base64 của đúng 32 byte")
        return key
    if not _IS_WINDOWS:
        raise RuntimeError("Thiếu OGK_DATA_KEY (base64 của 32 byte); DPAPI chỉ có trên Windows")
    import win32crypt

    path = Path(settings.signing_key_path).parent / "data_key.dpapi"
    if path.exists():
        return win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, _CRYPTPROTECT_UI_FORBIDDEN)[1]
    key = os.urandom(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(win32crypt.CryptProtectData(
        key, "OGK data key", None, None, None, _CRYPTPROTECT_LOCAL_MACHINE | _CRYPTPROTECT_UI_FORBIDDEN))
    return key


def _aes() -> AESGCM:
    if _key is None:
        raise RuntimeError("chưa đặt khóa dữ liệu (crypto.set_key)")
    return AESGCM(_key)


class EncryptedText(TypeDecorator):
    """Lưu "v1:" + base64(nonce12 || ciphertext+tag); AAD = tên bảng.cột. Giá trị cũ không có tiền tố đọc nguyên."""

    impl = Text
    cache_ok = True

    def __init__(self, aad: str):
        super().__init__()
        self.aad = aad

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        nonce = os.urandom(12)
        ct = _aes().encrypt(nonce, value.encode(), self.aad.encode())
        return _PREFIX + base64.b64encode(nonce + ct).decode()

    def process_result_value(self, value, dialect):
        if value is None or not value.startswith(_PREFIX):
            return value
        raw = base64.b64decode(value[len(_PREFIX):])
        return _aes().decrypt(raw[:12], raw[12:], self.aad.encode()).decode()
