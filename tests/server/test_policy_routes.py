from conftest import as_parent, dev_headers, enroll_device, login, make_child

from ogk.common.policy import default_policy_body, verify_policy
from ogk.server import routes_policy


def _body(**over) -> dict:
    return {**default_policy_body().model_dump(), **over}


def test_new_child_has_default_policy_v1(client):
    cid = make_child(client, login(client))
    p = client.get(f"/children/{cid}/policy").json()["policy"]
    assert p["version"] == 1 and p["child_id"] == cid and p["weekday_quota_min"] == 90


def test_put_bumps_version_and_audits(client):
    csrf = login(client)
    cid = make_child(client, csrf)
    r = client.put(f"/children/{cid}/policy", json=_body(weekday_quota_min=3), headers={"X-CSRF-Token": csrf})
    assert r.json() == {"version": 2}
    assert client.get(f"/children/{cid}/policy").json()["policy"]["weekday_quota_min"] == 3
    upd = [e for e in client.get(f"/children/{cid}/audit").json() if e["action"] == "policy_updated"]
    assert len(upd) == 1
    assert '"weekday_quota_min":90' in upd[0]["old_json"] and '"weekday_quota_min":3' in upd[0]["new_json"]


def test_put_requires_csrf(client):
    csrf = login(client)
    cid = make_child(client, csrf)
    assert client.put(f"/children/{cid}/policy", json=_body()).status_code == 403


def test_device_gets_verifiable_policy(client, app):
    csrf = login(client)
    cid = make_child(client, csrf)
    t = enroll_device(client, csrf, cid)
    resp = client.get("/policy", headers=dev_headers(t)).json()
    assert resp["policy"]["child_id"] == cid
    assert verify_policy(resp["policy"], resp["signature"], app.state.signing_key.public_key()) is True


def test_put_invalid_schedule_422(client):
    csrf = login(client)
    cid = make_child(client, csrf)
    bad = _body(schedule=["1" * 48] * 6)
    assert client.put(f"/children/{cid}/policy", json=bad, headers={"X-CSRF-Token": csrf}).status_code == 422
    assert client.get(f"/children/{cid}/policy").json()["policy"]["version"] == 1


def test_put_idor_404(client):
    cid = make_child(client, login(client))
    csrf_b = as_parent(client, "b@example.com")
    assert client.put(f"/children/{cid}/policy", json=_body(), headers={"X-CSRF-Token": csrf_b}).status_code == 404
    assert client.get(f"/children/{cid}/policy").status_code == 404


def test_version_race_returns_409(client, monkeypatch):
    csrf = login(client)
    cid = make_child(client, csrf)
    monkeypatch.setattr(routes_policy, "next_version", lambda db, child_id: 1)
    assert client.put(f"/children/{cid}/policy", json=_body(), headers={"X-CSRF-Token": csrf}).status_code == 409
