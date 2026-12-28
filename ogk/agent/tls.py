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


def match_pin(pin: str, der: bytes) -> None:
    fp = cert_fingerprint(der)
    if not hmac.compare_digest(fp, pin):
        raise PinMismatch(f"vân tay server {fp} khác vân tay đã ghim {pin}")


def response_cert(response) -> bytes:
    """DER chứng chỉ server của một httpx.Response."""
    return response.extensions["network_stream"].get_extra_info("ssl_object").getpeercert(True)


def pin_at_handshake(ctx: ssl.SSLContext, store) -> None:
    """Kiểm vân tay ngay sau bắt tay TLS, trước khi gửi token (HTTP lẫn WebSocket dùng ctx này)."""
    class PinnedSocket(ssl.SSLSocket):
        def do_handshake(self, *args):
            super().do_handshake(*args)
            check_pin(store, self.getpeercert(True))

    ctx.sslsocket_class = PinnedSocket


def check_pin(store, der: bytes) -> None:
    """So vân tay với kv `tls_pin`; chưa có pin thì ghim lần đầu (chứng chỉ đã qua kiểm tra CA)."""
    pin = store.get("tls_pin")
    if not pin:
        fp = cert_fingerprint(der)
        store.set("tls_pin", fp)
        log.warning("Ghim lần đầu vân tay chứng chỉ server: %s", fp)
    else:
        match_pin(pin, der)
