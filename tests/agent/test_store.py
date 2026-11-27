from datetime import datetime, timedelta, timezone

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
