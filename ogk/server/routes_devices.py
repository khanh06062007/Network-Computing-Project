import secrets
from datetime import timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ogk.server import audit, clock
from ogk.server.db import get_db
from ogk.server.deps import (ACCESS_TTL, client_ip, current_device, get_owned_child, get_owned_device,
                             issue_access_token, require_csrf)
from ogk.server.models import Child, Command, DailyUsage, Device, EnrollCode, Parent
from ogk.server.routes_policy import latest
from ogk.server.security import new_token, sha256_hex

router = APIRouter(tags=["devices"])

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_TTL = timedelta(minutes=10)
_VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class EnrollIn(BaseModel):
    code: str = Field(max_length=20)
    fingerprint: str = Field(min_length=1, max_length=200)


class RefreshIn(BaseModel):
    device_id: int
    refresh_token: str = Field(max_length=200)


class HeartbeatIn(BaseModel):
    policy_version: int = Field(ge=0)
    quota_used_sec: int = Field(ge=0, le=86400)
    status: Literal["active", "idle", "locked"]


class CommandIn(BaseModel):
    kind: Literal["lock", "unlock", "add_time", "wipe"]
    arg: int = 0

    @model_validator(mode="after")
    def _arg(self):
        if self.kind == "add_time" and not 1 <= self.arg <= 240:
            raise ValueError("add_time cần arg 1..240 phút")
        if self.kind != "add_time" and self.arg != 0:
            raise ValueError("lệnh này không nhận arg")
        return self


def _tokens(request: Request, device: Device, refresh: str) -> dict:
    return {"access_token": issue_access_token(request.app.state.settings, device), "refresh_token": refresh,
            "expires_in": int(ACCESS_TTL.total_seconds())}


@router.post("/children/{child_id}/enroll-codes", status_code=201)
def create_enroll_code(child_id: int, request: Request, parent: Parent = Depends(require_csrf),
                       db: Session = Depends(get_db)):
    child = get_owned_child(db, parent, child_id)
    code = EnrollCode(code="".join(secrets.choice(CODE_ALPHABET) for _ in range(8)), child_id=child.id,
                      expires_at=clock.now() + CODE_TTL)
    db.add(code)
    audit.record(db, action="enroll_code_created", ip=client_ip(request), parent_id=parent.id, child_id=child.id)
    db.commit()
    return {"code": code.code, "expires_at": code.expires_at}


@router.post("/enroll", status_code=201)
def enroll(body: EnrollIn, request: Request, db: Session = Depends(get_db)):
    if not request.app.state.enroll_limiter.hit(client_ip(request)):
        raise HTTPException(429, "Thử quá nhiều lần, vui lòng đợi")
    refresh, now, norm = new_token(), clock.now(), body.code.strip().upper()
    # giành mã nguyên tử: hai request cùng mã thì chỉ một request cập nhật được
    claimed = db.execute(update(EnrollCode).where(EnrollCode.code == norm, EnrollCode.used_at.is_(None),
                                                  EnrollCode.expires_at > now).values(used_at=now))
    if claimed.rowcount != 1:
        raise HTTPException(400, "Mã ghép không hợp lệ hoặc đã hết hạn")
    code = db.get(EnrollCode, norm)
    device = Device(child_id=code.child_id, fingerprint_hash=sha256_hex(body.fingerprint),
                    refresh_hash=sha256_hex(refresh))
    db.add(device)
    db.flush()
    # Điểm ghi nhận sự đồng ý của phụ huynh (Nghị định 13/2023): mã do phụ huynh tạo, thiết bị dùng mã.
    audit.record(db, action="device_enrolled", actor="device", ip=client_ip(request),
                 parent_id=db.get(Child, code.child_id).parent_id, child_id=code.child_id,
                 new={"device_id": device.id})
    db.commit()
    return {"device_id": device.id, "child_id": device.child_id, **_tokens(request, device, refresh)}


@router.post("/token/refresh")
def refresh_token(body: RefreshIn, request: Request, db: Session = Depends(get_db)):
    refresh = new_token()
    # xoay vòng có điều kiện: hai lần refresh cùng token thì chỉ một lần thắng
    rotated = db.execute(update(Device).where(Device.id == body.device_id, Device.revoked_at.is_(None),
                                              Device.refresh_hash == sha256_hex(body.refresh_token))
                         .values(refresh_hash=sha256_hex(refresh)))
    if rotated.rowcount != 1:
        gone = db.get(Device, body.device_id)
        if gone is not None and gone.revoked_at is not None:
            raise HTTPException(403, "Thiết bị đã bị phụ huynh gỡ")
        raise HTTPException(401, "Refresh token không hợp lệ")
    db.commit()
    device = db.get(Device, body.device_id)
    return _tokens(request, device, refresh)


@router.get("/devices/me")
def device_me(device: Device = Depends(current_device)):
    return {"id": device.id, "child_id": device.child_id}


@router.delete("/devices/{device_id}", status_code=204)
def revoke_device(device_id: int, request: Request, parent: Parent = Depends(require_csrf),
                  db: Session = Depends(get_db)):
    device = get_owned_device(db, parent, device_id)
    device.revoked_at = clock.now()
    audit.record(db, action="device_revoked", ip=client_ip(request), parent_id=parent.id, child_id=device.child_id,
                 old={"device_id": device.id})
    db.commit()


@router.post("/heartbeat")
def heartbeat(body: HeartbeatIn, device: Device = Depends(current_device), db: Session = Depends(get_db)):
    now = clock.now()
    pending = list(db.scalars(select(Command).where(Command.device_id == device.id, Command.delivered_at.is_(None))
                              .order_by(Command.id)))
    device.policy_version, device.quota_used_sec = body.policy_version, body.quota_used_sec
    day = now.astimezone(_VN_TZ).date().isoformat()
    db.execute(
        sqlite_insert(DailyUsage)
        .values(child_id=device.child_id, device_id=device.id, day=day, used_sec=body.quota_used_sec)
        .on_conflict_do_update(index_elements=["device_id", "day"], set_={"used_sec": body.quota_used_sec})
    )
    delivered = []
    for c in pending:
        res = db.execute(
            update(Command)
            .where(Command.id == c.id, Command.delivered_at.is_(None))
            .values(delivered_at=now)
        )
        if res.rowcount == 1:
            delivered.append({"id": c.id, "kind": c.kind, "arg": c.arg})
    db.commit()
    return {"policy_version": latest(db, device.child_id).version,
            "commands": delivered,
            "server_time": now}


@router.post("/devices/{device_id}/commands", status_code=201)
def send_command(device_id: int, body: CommandIn, request: Request, parent: Parent = Depends(require_csrf),
                 db: Session = Depends(get_db)):
    device = get_owned_device(db, parent, device_id)
    cmd = Command(device_id=device.id, kind=body.kind, arg=body.arg)
    db.add(cmd)
    audit.record(db, action=f"command_{body.kind}", ip=client_ip(request), parent_id=parent.id,
                 child_id=device.child_id, new={"device_id": device.id, "arg": body.arg})
    db.commit()
    return {"id": cmd.id}
