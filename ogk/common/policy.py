"""Schema chính sách dùng chung cho server và agent, kèm ký/kiểm chữ ký Ed25519."""
import base64
import binascii
import json
import re
from datetime import datetime
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import BaseModel, Field, field_validator

CATEGORIES = ("education", "entertainment", "social", "games", "inappropriate", "uncategorized")
# Lược đồ sự kiện F3 + clock_tamper (chống chỉnh đồng hồ, F1) — xem roadmap
EVENT_TYPES = frozenset({
    "app_start", "app_stop", "domain_query", "blocked_app", "blocked_domain",
    "quota_warning", "locked", "unlock_request", "override_granted", "clock_tamper",
})
# NT6: luôn được phép, không phụ thuộc chính sách (cộng thêm PolicyBody.school_domains)
ALWAYS_ALLOWED_DOMAINS = frozenset({
    "tongdai111.vn",      # Tổng đài quốc gia bảo vệ trẻ em 111
    "moet.gov.vn",        # Bộ Giáo dục và Đào tạo
    "chinhphu.vn",
    "dichvucong.gov.vn",
    "microsoft.com", "windowsupdate.com", "msftconnecttest.com",  # cập nhật/kiểm tra mạng của Windows
})
# Không bao giờ bị kill (hệ thống, trợ năng, chính agent)
PROTECTED_PROCESSES = frozenset({
    "explorer.exe", "csrss.exe", "winlogon.exe", "logonui.exe", "lsass.exe", "services.exe", "svchost.exe",
    "dwm.exe", "smss.exe", "wininit.exe", "taskmgr.exe", "sihost.exe", "ctfmon.exe", "fontdrvhost.exe",
    "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "lockapp.exe",
    "narrator.exe", "magnify.exe", "osk.exe", "python.exe", "pythonw.exe", "ogk.exe",
})
_SUBJECT_BAD = re.compile(r"[^A-Za-z0-9._ -]")


def safe_subject(s: str) -> str:
    """Đưa tên ứng dụng/miền về dạng server chấp nhận (^[A-Za-z0-9._ -]+$, ≤ 253 ký tự)."""
    s = _SUBJECT_BAD.sub("_", s.strip())[:253]
    return s or "unknown"


Category = Literal["education", "entertainment", "social", "games", "inappropriate", "uncategorized"]


class AppRule(BaseModel):
    name: str = Field(min_length=1, max_length=260)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    action: Literal["allow", "block"]
    category: Category | None = None

    @field_validator("name")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.lower()


class DomainRule(BaseModel):
    """Khớp tên miền và mọi tên miền con của nó."""

    domain: str = Field(pattern=r"^[A-Za-z0-9.-]{1,253}$")
    action: Literal["allow", "block"]

    @field_validator("domain")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.lower().strip(".")


class PolicyBody(BaseModel):
    weekday_quota_min: int = Field(ge=0, le=1440)
    weekend_quota_min: int = Field(ge=0, le=1440)
    # 7 chuỗi (chỉ số 0 = Thứ Hai), mỗi chuỗi 48 ô 30 phút; ô i = phút [30i, 30i+30)
    schedule: list[str] = Field(min_length=7, max_length=7)
    app_rules: list[AppRule] = []
    domain_rules: list[DomainRule] = []
    category_actions: dict[Category, Literal["allow", "block", "limit"]]
    category_budgets_min: dict[Category, int] = {}
    safesearch: bool = True
    offline_grace_days: int = Field(default=7, ge=1, le=30)
    school_domains: list[str] = Field(default=[], max_length=20)  # NT6: cổng thông tin trường của trẻ

    @field_validator("schedule")
    @classmethod
    def _schedule(cls, v: list[str]) -> list[str]:
        for row in v:
            if len(row) != 48 or set(row) - {"0", "1"}:
                raise ValueError("mỗi ngày phải là 48 ký tự 0/1")
        return v


class Policy(PolicyBody):
    child_id: int
    version: int
    issued_at: datetime


def default_policy_body() -> PolicyBody:
    """Chính sách mặc định cho trẻ 6–11 tuổi."""
    day = "0" * 14 + "1" * 28 + "0" * 6  # cho phép 07:00–21:00
    return PolicyBody(
        weekday_quota_min=90,
        weekend_quota_min=120,
        schedule=[day] * 7,
        category_actions={
            "education": "allow",
            "entertainment": "limit",
            "social": "block",
            "games": "limit",
            "inappropriate": "block",
            "uncategorized": "allow",
        },
        category_budgets_min={"entertainment": 60, "games": 45},
        safesearch=True,
    )


def is_allowed_slot(schedule: list[str], weekday: int, minute_of_day: int) -> bool:
    return schedule[weekday][minute_of_day // 30] == "1"


def canonical_json(data: dict) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()


def sign_policy(policy: Policy, key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.sign(canonical_json(policy.model_dump(mode="json")))).decode()


def verify_policy(policy_json: dict, signature: str, pub: Ed25519PublicKey) -> bool:
    try:
        pub.verify(base64.b64decode(signature, validate=True), canonical_json(policy_json))
        return True
    except (InvalidSignature, binascii.Error, ValueError):
        return False
