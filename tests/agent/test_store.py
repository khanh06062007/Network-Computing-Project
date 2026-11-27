import sqlite3
import sys
from datetime import datetime, timedelta, timezone

import pytest

from ogk.agent.store import LocalStore

T0 = datetime(2026, 11, 27, 1, 0, tzinfo=timezone.utc)


def test_kv_roundtrip(tmp_path):
    s = LocalStore(tmp_path / "a.db")
    assert s.get("x") is None
    s.set("x", "1")
    s.set("x", "2")
    assert s.get("x") == "2"
    s.delete("x")
    assert s.get("x") is None


def test_usage_default_and_save(tmp_path):
    s = LocalStore(tmp_path / "a.db")
    assert s.load_usage("2026-11-27") == (0.0, 0)
    s.save_usage("2026-11-27", 125.5, 900)
    assert s.load_usage("2026-11-27") == (125.5, 900)


def test_events_queue(tmp_path):
    s = LocalStore(tmp_path / "a.db")
    ids = [s.add_event("app_start", f"a{i}.exe", T0 + timedelta(seconds=10 - i)) for i in range(3)]
    batch = s.pending_events(2)
    assert [e["subject"] for e in batch] == ["a2.exe", "a1.exe"]
    assert set(batch[0]) == {"event_id", "ts", "type", "subject", "duration_sec", "policy_id"}
    s.ack_events([e["event_id"] for e in batch])
    assert [e["event_id"] for e in s.pending_events()] == [ids[0]]


def test_event_ts_is_iso_with_offset(tmp_path):
    s = LocalStore(tmp_path / "a.db")
    s.add_event("locked", "quota", T0)
    assert s.pending_events()[0]["ts"] == "2026-11-27T01:00:00+00:00"


def test_persists_across_reopen(tmp_path):
    LocalStore(tmp_path / "a.db").set("k", "v")
    assert LocalStore(tmp_path / "a.db").get("k") == "v"


def test_wipe(tmp_path):
    s = LocalStore(tmp_path / "a.db")
    s.save_usage("d", 1, 0)
    s.add_event("locked", "quota", T0)
    s.set("device_id", "1")
    s.wipe()
    assert s.pending_events() == [] and s.load_usage("d") == (0.0, 0) and s.get("device_id") == "1"


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI chỉ có trên Windows")
def test_tokens_wrapped_with_dpapi(tmp_path):
    s = LocalStore(tmp_path / "a.db")
    s.set("access_token", "tok-bi-mat-123")
    s.set("device_id", "5")
    raw = dict(sqlite3.connect(tmp_path / "a.db").execute("SELECT key, value FROM kv").fetchall())
    assert raw["access_token"].startswith("dpapi:") and "tok-bi-mat-123" not in raw["access_token"]
    assert raw["device_id"] == "5"
    assert s.get("access_token") == "tok-bi-mat-123"


def test_old_plaintext_token_still_reads(tmp_path):
    s = LocalStore(tmp_path / "a.db")
    s._q("INSERT INTO kv VALUES('refresh_token', 'cu-chua-ma-hoa')")
    assert s.get("refresh_token") == "cu-chua-ma-hoa"


def test_non_windows_keeps_plain(tmp_path, monkeypatch):
    import ogk.agent.store as store_mod
    monkeypatch.setattr(store_mod.sys, "platform", "linux")
    s = LocalStore(tmp_path / "a.db")
    s.set("refresh_token", "r1")
    assert s._q("SELECT value FROM kv WHERE key='refresh_token'")[0][0] == "r1" and s.get("refresh_token") == "r1"
