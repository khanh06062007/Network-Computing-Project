import json
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ogk.agent.policy_cache import PolicyCache
from ogk.agent.store import LocalStore
from ogk.common.policy import Policy, default_policy_body, sign_policy

NOW = datetime(2026, 11, 27, 1, 0, tzinfo=timezone.utc)
KEY = Ed25519PrivateKey.generate()


def signed(version=1, child_id=7, key=KEY, **over):
    p = Policy(child_id=child_id, version=version, issued_at=NOW, **{**default_policy_body().model_dump(), **over})
    return p.model_dump(mode="json"), sign_policy(p, key)


@pytest.fixture
def cache(tmp_path):
    return PolicyCache(LocalStore(tmp_path / "a.db"), KEY.public_key(), child_id=7)


def test_accepts_signed(cache):
    assert cache.accept(*signed(weekday_quota_min=3), now=NOW) is True
    assert cache.version == 1 and cache.current.weekday_quota_min == 3


def test_rejects_bad_signature(cache):
    assert cache.accept(*signed(key=Ed25519PrivateKey.generate()), now=NOW) is False
    assert cache.current is None and cache.version == 0


def test_rejects_other_child(cache):
    assert cache.accept(*signed(child_id=8), now=NOW) is False


def test_rejects_downgrade(cache):
    assert cache.accept(*signed(version=3), now=NOW)
    assert cache.accept(*signed(version=2), now=NOW) is False
    assert cache.version == 3


def test_tampered_store_ignored(tmp_path):
    store = LocalStore(tmp_path / "a.db")
    PolicyCache(store, KEY.public_key(), 7).accept(*signed(), now=NOW)
    data = json.loads(store.get("policy_json"))
    data["weekday_quota_min"] = 1440
    store.set("policy_json", json.dumps(data))
    assert PolicyCache(store, KEY.public_key(), 7).current is None


def test_fail_closed_after_grace(cache):
    cache.accept(*signed(version=4, weekday_quota_min=500,
                         category_actions={c: "allow" for c in default_policy_body().category_actions}), now=NOW)
    assert cache.effective(NOW + timedelta(days=7)).version == 4
    fallback = cache.effective(NOW + timedelta(days=7, seconds=1))
    assert fallback.version == 0 and fallback.category_actions["social"] == "block"
    assert fallback.weekday_quota_min == 90 and fallback.child_id == 7


def test_mark_synced_extends_grace(cache):
    cache.accept(*signed(version=4), now=NOW)
    cache.mark_synced(NOW + timedelta(days=6))
    assert cache.effective(NOW + timedelta(days=12)).version == 4


def test_no_policy_is_default(cache):
    assert cache.effective(NOW).version == 0
