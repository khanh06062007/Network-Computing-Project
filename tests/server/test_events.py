import uuid
from datetime import datetime, timezone

import pytest
from conftest import dev_headers, enroll_device, login, make_child

from ogk.server.models import Event


def ev(**over) -> dict:
    return {"event_id": str(uuid.uuid4()), "ts": "2026-11-25T08:00:00+07:00", "type": "app_start",
            "subject": "notepad.exe", "duration_sec": 0, "policy_id": 1, **over}


@pytest.fixture
def dev(client):
    csrf = login(client)
    return enroll_device(client, csrf, make_child(client, csrf))


def post(client, dev, events):
    return client.post("/events", json={"events": events}, headers=dev_headers(dev))


def test_batch_idempotent(client, dev):
    batch = [ev(), ev(type="domain_query", subject="vnexpress.net"), ev(type="app_stop", duration_sec=60)]
    assert post(client, dev, batch).json() == {"accepted": 3, "duplicates": 0}
    assert post(client, dev, batch).json() == {"accepted": 0, "duplicates": 3}


def test_duplicate_within_batch(client, dev):
    e = ev()
    assert post(client, dev, [e, e]).json() == {"accepted": 1, "duplicates": 1}


@pytest.mark.parametrize("subject", ["https://example.com/a?b=1", "example.com/path", "a=b", ""])
def test_full_url_rejected(client, dev, subject):
    assert post(client, dev, [ev(subject=subject)]).status_code == 422


def test_unknown_type_rejected(client, dev):
    assert post(client, dev, [ev(type="keystroke")]).status_code == 422


def test_clock_tamper_type_accepted(client, dev):
    assert post(client, dev, [ev(type="clock_tamper", subject="system_clock")]).json()["accepted"] == 1


def test_batch_size_limit(client, dev):
    assert post(client, dev, [ev() for _ in range(501)]).status_code == 422
    assert post(client, dev, []).status_code == 422


def test_naive_ts_rejected(client, dev):
    assert post(client, dev, [ev(ts="2026-11-25T08:00:00")]).status_code == 422


def test_ts_normalized_to_utc(app, client, dev):
    post(client, dev, [ev()])
    with app.state.sessionmaker() as s:
        assert s.query(Event).one().ts == datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc)


def test_device_id_taken_from_token(app, client, dev):
    post(client, dev, [ev(device_id=999, child_id=999)])
    with app.state.sessionmaker() as s:
        e = s.query(Event).one()
        assert (e.device_id, e.child_id) == (dev["device_id"], dev["child_id"])


def test_events_require_device_token(client):
    assert client.post("/events", json={"events": [ev()]}).status_code == 401
