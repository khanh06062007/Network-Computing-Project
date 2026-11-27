"""TLS của agent (F5): chỉ tin CA riêng, TLS >= 1.2, kiểm tên máy, ghim vân tay SHA-256 chứng chỉ server."""
import hashlib
import hmac
import logging
import ssl
from pathlib import Path

log = logging.getLogger("ogk.agent")


class PinMismatch(Exception):
    """Vân tay chứng chỉ server khác vân tay đã ghim."""


def make_ssl_context(ca_path: Path | None) -> ssl.SSLContext:
    """ca_path=None: dùng kho CA của hệ thống (server có chứng chỉ công khai)."""
    ctx = ssl.create_default_context(cafile=str(ca_path) if ca_path else None)  # có cafile thì chỉ tin CA đó
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def cert_fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def normalize_pin(pin: str) -> str:
    return pin.replace(":", "").strip().lower()


def check_pin(store, der: bytes) -> None:
    """So vân tay với kv `tls_pin`; chưa có pin thì ghim lần đầu (chứng chỉ đã qua kiểm tra CA)."""
    fp = cert_fingerprint(der)
    pin = store.get("tls_pin")
    if not pin:
        store.set("tls_pin", fp)
        log.warning("Ghim lần đầu vân tay chứng chỉ server: %s", fp)
    elif not hmac.compare_digest(fp, pin):
        raise PinMismatch(f"vân tay server {fp} khác vân tay đã ghim {pin}")
