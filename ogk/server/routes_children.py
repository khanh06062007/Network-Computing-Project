from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ogk.common.policy import default_policy_body
from ogk.server import audit, clock
from ogk.server.db import get_db
from ogk.server.deps import client_ip, current_parent, get_owned_child, require_csrf
from ogk.server.models import AuditLog, Child, Parent
from ogk.server.routes_policy import publish_policy

router = APIRouter(prefix="/children", tags=["children"])


class ChildIn(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    birth_year: int

    @field_validator("birth_year")
    @classmethod
    def _year(cls, v: int) -> int:
        if not 2005 <= v <= clock.now().year:
            raise ValueError("năm sinh không hợp lệ")
        return v


def _out(c: Child) -> dict:
    return {"id": c.id, "name": c.name, "birth_year": c.birth_year}


@router.post("", status_code=201)
def create_child(body: ChildIn, request: Request, parent: Parent = Depends(require_csrf),
                 db: Session = Depends(get_db)):
    child = Child(parent_id=parent.id, name=body.name, birth_year=body.birth_year)
    db.add(child)
    db.flush()
    publish_policy(db, child, default_policy_body(), request.app.state.signing_key)
    audit.record(db, action="child_created", ip=client_ip(request), parent_id=parent.id, child_id=child.id,
                 new=_out(child))
    db.commit()
    return _out(child)


@router.get("")
def list_children(parent: Parent = Depends(current_parent), db: Session = Depends(get_db)):
    return [_out(c) for c in db.scalars(select(Child).where(Child.parent_id == parent.id).order_by(Child.id))]


@router.get("/{child_id}")
def child_detail(child_id: int, parent: Parent = Depends(current_parent), db: Session = Depends(get_db)):
    child = get_owned_child(db, parent, child_id)
    devices = [{"id": d.id, "created_at": d.created_at, "last_seen": d.last_seen, "revoked": d.revoked_at is not None}
               for d in child.devices]
    return {**_out(child), "devices": devices}


@router.get("/{child_id}/audit")
def child_audit(child_id: int, limit: int = Query(50, ge=1, le=200), before_id: int | None = None,
                parent: Parent = Depends(current_parent), db: Session = Depends(get_db)):
    get_owned_child(db, parent, child_id)
    q = select(AuditLog).where(AuditLog.child_id == child_id)
    if before_id is not None:
        q = q.where(AuditLog.id < before_id)
    rows = db.scalars(q.order_by(AuditLog.id.desc()).limit(limit))
    return [{"id": a.id, "ts": a.ts, "actor": a.actor, "action": a.action, "ip": a.ip,
             "old_json": a.old_json, "new_json": a.new_json} for a in rows]
