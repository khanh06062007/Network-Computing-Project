import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ogk.common.policy import Policy, PolicyBody, canonical_json, sign_policy
from ogk.server import audit, clock
from ogk.server.db import get_db
from ogk.server.deps import client_ip, current_device, current_parent, get_owned_child, require_csrf
from ogk.server.models import Child, Device, Parent, PolicyVersion

router = APIRouter(tags=["policy"])

_META = ("child_id", "version", "issued_at")


def next_version(db: Session, child_id: int) -> int:
    return (db.scalar(select(func.max(PolicyVersion.version)).where(PolicyVersion.child_id == child_id)) or 0) + 1


def publish_policy(db: Session, child: Child, body: PolicyBody, signing_key) -> PolicyVersion:
    """Tạo phiên bản mới đã ký (chưa commit). Đua phiên bản → 409."""
    policy = Policy(child_id=child.id, version=next_version(db, child.id), issued_at=clock.now(), **body.model_dump())
    row = PolicyVersion(child_id=child.id, version=policy.version,
                        body_json=canonical_json(policy.model_dump(mode="json")).decode(),
                        signature=sign_policy(policy, signing_key))
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Chính sách vừa được cập nhật ở nơi khác, hãy tải lại")
    return row


def latest(db: Session, child_id: int) -> PolicyVersion:
    return db.scalar(select(PolicyVersion).where(PolicyVersion.child_id == child_id)
                     .order_by(PolicyVersion.version.desc()).limit(1))


def _out(row: PolicyVersion) -> dict:
    return {"policy": json.loads(row.body_json), "signature": row.signature}


@router.get("/children/{child_id}/policy")
def get_child_policy(child_id: int, parent: Parent = Depends(current_parent), db: Session = Depends(get_db)):
    return _out(latest(db, get_owned_child(db, parent, child_id).id))


@router.put("/children/{child_id}/policy")
def put_child_policy(child_id: int, body: PolicyBody, request: Request, parent: Parent = Depends(require_csrf),
                     db: Session = Depends(get_db)):
    child = get_owned_child(db, parent, child_id)
    prev = json.loads(latest(db, child.id).body_json)
    row = publish_policy(db, child, body, request.app.state.signing_key)
    audit.record(db, action="policy_updated", ip=client_ip(request), parent_id=parent.id, child_id=child.id,
                 old={k: v for k, v in prev.items() if k not in _META}, new=body.model_dump(mode="json"))
    db.commit()
    return {"version": row.version}


@router.get("/policy")
def get_device_policy(device: Device = Depends(current_device), db: Session = Depends(get_db)):
    return _out(latest(db, device.child_id))
