from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from ogk.common.policy import (
    Policy,
    PolicyBody,
    canonical_json,
    default_policy_body,
    is_allowed_slot,
    sign_policy,
    verify_policy,
)


def _policy() -> Policy:
    return Policy(child_id=1, version=1, issued_at=datetime(2026, 11, 25, tzinfo=timezone.utc),
                  **default_policy_body().model_dump())


def test_sign_verify_roundtrip():
    k, p = Ed25519PrivateKey.generate(), _policy()
    assert verify_policy(p.model_dump(mode="json"), sign_policy(p, k), k.public_key()) is True


def test_tampered_policy_rejected():
    k, p = Ed25519PrivateKey.generate(), _policy()
    sig = sign_policy(p, k)
    data = p.model_dump(mode="json")
    data["weekday_quota_min"] = 900
    assert verify_policy(data, sig, k.public_key()) is False


def test_garbage_signature_rejected():
    k, p = Ed25519PrivateKey.generate(), _policy()
    assert verify_policy(p.model_dump(mode="json"), "!!!", k.public_key()) is False


def test_canonical_json_key_order():
    assert canonical_json({"b": 1, "a": 2}) == canonical_json({"a": 2, "b": 1}) == b'{"a":2,"b":1}'


@pytest.mark.parametrize("schedule", [
    ["1" * 48] * 6,
    ["1" * 48] * 6 + ["1" * 47],
    ["1" * 48] * 6 + ["2" * 48],
])
def test_schedule_validation(schedule):
    with pytest.raises(ValidationError):
        PolicyBody(**{**default_policy_body().model_dump(), "schedule": schedule})


def test_is_allowed_slot():
    s = default_policy_body().schedule
    assert is_allowed_slot(s, 0, 7 * 60) is True
    assert is_allowed_slot(s, 0, 6 * 60 + 59) is False
    assert is_allowed_slot(s, 6, 21 * 60) is False
    assert is_allowed_slot(s, 6, 20 * 60 + 59) is True


def test_default_policy_values():
    d = default_policy_body()
    assert (d.weekday_quota_min, d.weekend_quota_min) == (90, 120)
    assert d.category_actions["social"] == "block"
    assert d.category_budgets_min["games"] == 45
    assert d.safesearch is True


def test_safe_subject():
    from ogk.common.policy import safe_subject
    assert safe_subject("notepad.exe") == "notepad.exe"
    assert safe_subject("game (1).exe") == "game _1_.exe"
    assert safe_subject("Trò chơi.exe") == "Tr_ ch_i.exe"
    assert safe_subject("") == "unknown"
    assert len(safe_subject("a" * 400)) == 253


def test_app_rule_category_and_school_domains():
    from ogk.common.policy import PROTECTED_PROCESSES, ALWAYS_ALLOWED_DOMAINS, AppRule
    assert AppRule(name="Game.exe", action="block", category="games").category == "games"
    assert default_policy_body().school_domains == []
    assert "explorer.exe" in PROTECTED_PROCESSES and "tongdai111.vn" in ALWAYS_ALLOWED_DOMAINS


def test_store_sanitizes_subject(tmp_path):
    from ogk.agent.store import LocalStore
    s = LocalStore(tmp_path / "a.db")
    s.add_event("app_start", "game (1).exe", datetime(2026, 11, 27, tzinfo=timezone.utc))
    assert s.pending_events()[0]["subject"] == "game _1_.exe"
