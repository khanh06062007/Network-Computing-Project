import pytest
from sqlalchemy.exc import IntegrityError

from ogk.server.models import Child, Device, Parent, PolicyVersion


def test_one_parent_many_children_many_devices(app):
    with app.state.sessionmaker() as s:
        p = Parent(email="ba@example.com", password_hash="x")
        c1, c2 = Child(name="An", birth_year=2017), Child(name="Bình", birth_year=2015)
        c1.devices = [Device(fingerprint_hash="f1", refresh_hash="r1"), Device(fingerprint_hash="f2", refresh_hash="r2")]
        c2.devices = [Device(fingerprint_hash="f3", refresh_hash="r3")]
        p.children = [c1, c2]
        s.add(p)
        s.commit()
        parent = s.get(Parent, p.id)
        assert len(parent.children) == 2
        assert sum(len(c.devices) for c in parent.children) == 3


def test_policy_version_unique(app):
    with app.state.sessionmaker() as s:
        p = Parent(email="ba@example.com", password_hash="x", children=[Child(name="An", birth_year=2017)])
        s.add(p)
        s.commit()
        cid = p.children[0].id
        s.add_all([
            PolicyVersion(child_id=cid, version=1, body_json="{}", signature="a"),
            PolicyVersion(child_id=cid, version=1, body_json="{}", signature="b"),
        ])
        with pytest.raises(IntegrityError):
            s.commit()
