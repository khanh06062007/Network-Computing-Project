import json
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ogk.common.policy import AppRule, DomainRule, PolicyBody
from ogk.server import audit, clock
from ogk.server.db import get_db
from ogk.server.deps import allow_child_or_parent, client_ip, current_device, require_csrf
from ogk.server.models import Child, ChildRequest, Command, Device, Parent
from ogk.server.routes_policy import latest, publish_policy

router = APIRouter(tags=["requests"])

_SUBJECT_RE = re.compile(r"^[A-Za-z0-9._ -]*$")
_EXE_RE = re.compile(r"^[a-z0-9._ -]+\.exe$")
_DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")


def _normalize_unblock_subject(subject: str) -> str:
    subj = subject.strip().lower()
    if subj.endswith(".exe"):
        if len(subj) <= 4 or not _EXE_RE.match(subj):
            raise ValueError("tên ứng dụng .exe không hợp lệ")
        AppRule(name=subj, action="allow")
        return subj
    dom = subj.rstrip(".")
    if not dom or len(dom) > 253 or not _DOMAIN_RE.match(dom):
        raise ValueError("tên miền không hợp lệ")
    DomainRule(domain=dom, action="allow")
    return dom


class RequestIn(BaseModel):
    kind: Literal["more_time", "unblock"]
    subject: str = Field(default="", max_length=253)
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def _validate(self):
        subj = self.subject.strip()
        if self.kind == "unblock":
            if not subj:
                raise ValueError("yêu cầu mở chặn cần subject")
            self.subject = _normalize_unblock_subject(subj)
            return self
        if not _SUBJECT_RE.match(subj):
            raise ValueError("subject không hợp lệ")
        self.subject = subj
        return self


class DecideIn(BaseModel):
    approve: bool
    response: str = Field(default="", max_length=500)
    minutes: int = Field(default=15, ge=1, le=240)


def _out(r: ChildRequest) -> dict:
    return {
        "id": r.id,
        "child_id": r.child_id,
        "device_id": r.device_id,
        "kind": r.kind,
        "subject": r.subject,
        "note": r.note,
        "status": r.status,
        "response": r.response,
        "created_at": r.created_at,
        "decided_at": r.decided_at,
    }


def _allow_subject_in_policy(body: PolicyBody, subject: str) -> None:
    subj = _normalize_unblock_subject(subject)
    if subj.endswith(".exe"):
        shas = list(dict.fromkeys(r.sha256 for r in body.app_rules if r.name == subj and r.sha256))
        sha_set = set(shas)
        body.app_rules = [r for r in body.app_rules if r.name != subj and r.sha256 not in sha_set]
        for sha in shas:
            body.app_rules.append(AppRule(name=subj, sha256=sha, action="allow", category=None))
        body.app_rules.append(AppRule(name=subj, action="allow", category=None))
        return
    body.domain_rules = [r for r in body.domain_rules if r.domain != subj]
    body.domain_rules.append(DomainRule(domain=subj, action="allow"))


@router.post("/device/requests", status_code=201)
def create_device_request(body: RequestIn, request: Request, device: Device = Depends(current_device),
                          db: Session = Depends(get_db)):
    req = ChildRequest(child_id=device.child_id, device_id=device.id,
                       kind=body.kind, subject=body.subject, note=body.note)
    db.add(req)
    db.flush()
    child = db.get(Child, device.child_id)
    audit.record(db, action="child_request", actor="device", ip=client_ip(request),
                 parent_id=child.parent_id if child else None, child_id=device.child_id,
                 new={"id": req.id, "kind": req.kind, "subject": req.subject})
    db.commit()
    return {"id": req.id}


@router.get("/device/requests")
def list_device_requests(device: Device = Depends(current_device), db: Session = Depends(get_db)):
    rows = db.scalars(select(ChildRequest).where(ChildRequest.child_id == device.child_id)
                      .order_by(ChildRequest.id.desc()))
    return [_out(r) for r in rows]


@router.get("/children/{child_id}/requests")
def list_child_requests(child_id: int, status: str | None = None,
                        child: Child = Depends(allow_child_or_parent), db: Session = Depends(get_db)):
    q = select(ChildRequest).where(ChildRequest.child_id == child.id)
    if status:
        q = q.where(ChildRequest.status == status)
    rows = db.scalars(q.order_by(ChildRequest.id.desc()))
    return [_out(r) for r in rows]


@router.post("/requests/{request_id}/decide")
def decide_request(request_id: int, body: DecideIn, request: Request,
                   parent: Parent = Depends(require_csrf), db: Session = Depends(get_db)):
    req = db.scalar(select(ChildRequest).join(Child, ChildRequest.child_id == Child.id)
                    .where(ChildRequest.id == request_id, Child.parent_id == parent.id))
    if req is None:
        raise HTTPException(404, "Không tìm thấy")
    if req.status != "pending":
        raise HTTPException(409, "Yêu cầu đã được xử lý")

    req.status = "approved" if body.approve else "denied"
    req.response = body.response
    req.decided_at = clock.now()

    if body.approve:
        if req.kind == "more_time":
            db.add(Command(device_id=req.device_id, kind="add_time", arg=body.minutes))
        elif req.kind == "unblock":
            child = db.get(Child, req.child_id)
            try:
                policy_body = PolicyBody.model_validate(json.loads(latest(db, child.id).body_json))
                _allow_subject_in_policy(policy_body, req.subject)
            except (ValidationError, ValueError) as exc:
                raise HTTPException(422, f"Subject không hợp lệ cho chính sách: {exc}")
            publish_policy(db, child, policy_body, request.app.state.signing_key)

    audit.record(db, action="request_decided", ip=client_ip(request), parent_id=parent.id, child_id=req.child_id,
                 new={"id": req.id, "status": req.status, "response": req.response})
    db.commit()
    return {"id": req.id, "status": req.status, "response": req.response}
