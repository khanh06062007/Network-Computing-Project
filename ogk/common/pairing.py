"""Gói ghép đôi (ghep-doi.json) và giao thức tìm server trong LAN — dùng chung cho app phụ huynh, bộ cài và agent.

Danh tính server = CA riêng + vân tay chứng chỉ + tên cố định SERVER_NAME trong SAN, không phụ thuộc địa chỉ IP.
Vì vậy đổi IP không phải cấp lại chứng chỉ; câu trả lời tìm server chỉ là gợi ý, luôn phải kiểm TLS trước khi dùng.
"""
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

SERVER_NAME = "ogk-server"
SERVER_PORT = 8443
DISCOVERY_PORT = 8444
BUNDLE_FILE = "ghep-doi.json"

_PIN = re.compile(r"[0-9a-f]{64}")
_URL = re.compile(r"https://\d{1,3}(\.\d{1,3}){3}:\d{1,5}")


@dataclass(frozen=True)
class Bundle:
    """Chỉ chứa thông tin công khai; không bao giờ có khóa bí mật."""

    urls: list[str]
    pin: str
    ca_pem: str
    pubkey_pem: str
    tls_name: str = SERVER_NAME

    def __post_init__(self):
        if not self.urls or not all(isinstance(u, str) and _URL.fullmatch(u) for u in self.urls):
            raise ValueError("địa chỉ server không hợp lệ")
        if not _PIN.fullmatch(self.pin):
            raise ValueError("vân tay chứng chỉ không hợp lệ")
        if "BEGIN CERTIFICATE" not in self.ca_pem or "BEGIN PUBLIC KEY" not in self.pubkey_pem:
            raise ValueError("thiếu chứng chỉ CA hoặc khóa công khai")
        if "PRIVATE KEY" in self.ca_pem + self.pubkey_pem:
            raise ValueError("gói ghép đôi không được chứa khóa bí mật")

    def save(self, path: Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Bundle":
        try:
            return cls(**json.loads(Path(path).read_text(encoding="utf-8")))
        except (TypeError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("tệp ghép đôi bị hỏng") from exc


def discovery_query(pin: str) -> bytes:
    return f"OGK? {pin}".encode()


def discovery_reply(query: bytes, pin: str, port: int) -> bytes | None:
    """Server chỉ trả lời agent đã biết vân tay của mình; None = im lặng."""
    return f"OGK! {pin} {port}".encode() if query == discovery_query(pin) else None


def parse_discovery_reply(data: bytes, pin: str) -> int | None:
    """Cổng HTTPS trong câu trả lời, None nếu không phải của server này."""
    m = re.fullmatch(rb"OGK! ([0-9a-f]{64}) (\d{1,5})", data)
    if not m or m[1].decode() != pin or not 0 < int(m[2]) < 65536:
        return None
    return int(m[2])
