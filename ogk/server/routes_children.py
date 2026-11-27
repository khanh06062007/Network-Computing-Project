from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ogk.common.policy import default_policy_body
from ogk.server import audit, clock
from ogk.server.db import get_db
from ogk.server.deps import allow_child_or_parent, client_ip, current_parent, get_owned_child, require_csrf
from ogk.server.models import AuditLog, Child, Parent, WebSession
from ogk.server.routes_policy import publish_policy
from ogk.server.security import hash_password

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


class ChildAccessIn(BaseModel):
    password: str = Field(min_length=6, max_length=256)


@router.post("/{child_id}/child-access")
def set_child_access(child_id: int, body: ChildAccessIn, request: Request,
                     parent: Parent = Depends(require_csrf), db: Session = Depends(get_db)):
    child = get_owned_child(db, parent, child_id)
    child.child_password_hash = hash_password(body.password)
    db.execute(delete(WebSession).where(WebSession.child_id == child.id, WebSession.role == "child-view"))
    audit.record(db, action="child_access_set", ip=client_ip(request), parent_id=parent.id, child_id=child.id)
    db.commit()
    return {"child_id": child.id, "enabled": True}


@router.get("/{child_id}/audit")
def child_audit(child_id: int, request: Request, limit: int = Query(50, ge=1, le=200),
                before_id: int | None = None,
                child: Child = Depends(allow_child_or_parent), db: Session = Depends(get_db)):
    q = select(AuditLog).where(AuditLog.child_id == child.id)
    if before_id is not None:
        q = q.where(AuditLog.id < before_id)
    rows = db.scalars(q.order_by(AuditLog.id.desc()).limit(limit))
    is_child_view = request.state.web_session.role == "child-view"
    out = []
    for a in rows:
        item = {"id": a.id, "ts": a.ts, "actor": a.actor, "action": a.action,
                "old_json": a.old_json, "new_json": a.new_json}
        if not is_child_view:
            item["ip"] = a.ip
        out.append(item)
    return out
