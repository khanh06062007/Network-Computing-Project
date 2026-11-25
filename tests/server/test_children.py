from conftest import as_parent, login, make_child

from ogk.server.models import AuditLog


def test_create_and_list_children(client):
    csrf = login(client)
    make_child(client, csrf, "Bé An")
    make_child(client, csrf, "Bình")
    names = [c["name"] for c in client.get("/children").json()]
    assert names == ["Bé An", "Bình"]


def test_birth_year_validated(client):
    csrf = login(client)
    r = client.post("/children", json={"name": "X", "birth_year": 1990}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 422


def test_idor_other_parent_gets_404(client):
    cid = make_child(client, login(client, "a@example.com"))
    as_parent(client, "b@example.com")
    assert client.get(f"/children/{cid}").status_code == 404
    assert client.get(f"/children/{cid}/audit").status_code == 404
    assert client.get("/children").json() == []


def test_child_created_is_audited(client):
    cid = make_child(client, login(client))
    entries = client.get(f"/children/{cid}/audit").json()
    created = [e for e in entries if e["action"] == "child_created"]
    assert len(created) == 1
    assert created[0]["ip"] == "testclient"
    assert "Bé An" in created[0]["new_json"]


def test_audit_pagination(app, client):
    cid = make_child(client, login(client))
    with app.state.sessionmaker() as s:
        s.add_all([AuditLog(child_id=cid, action=f"x{i}") for i in range(3)])
        s.commit()
    first = client.get(f"/children/{cid}/audit?limit=1").json()
    assert [e["action"] for e in first] == ["x2"]
    older = client.get(f"/children/{cid}/audit?limit=50&before_id={first[0]['id']}").json()
    assert [e["action"] for e in older] == ["x1", "x0", "child_created"]
    assert client.get(f"/children/{cid}/audit?limit=201").status_code == 422


def test_child_detail_lists_devices(client):
    cid = make_child(client, login(client))
    body = client.get(f"/children/{cid}").json()
    assert body["name"] == "Bé An" and body["devices"] == []
