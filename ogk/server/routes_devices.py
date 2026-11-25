import hmac
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ogk.server import audit, clock
from ogk.server.db import get_db
from ogk.server.deps import (ACCESS_TTL, client_ip, current_device, get_owned_child, get_owned_device,
                             issue_access_token, require_csrf)
from ogk.server.models import Child, Device, EnrollCode, Parent
from ogk.server.security import new_token, sha256_hex

router = APIRouter(tags=["devices"])

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_TTL = timedelta(minutes=10)


class EnrollIn(BaseModel):
    code: str = Field(max_length=20)
    fingerprint: str = Field(min_length=1, max_length=200)


class RefreshIn(BaseModel):
    device_id: int
    refresh_token: str = Field(max_length=200)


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
    code = db.get(EnrollCode, body.code.strip().upper())
    if code is None or code.used_at is not None or code.expires_at <= clock.now():
        raise HTTPException(400, "Mã ghép không hợp lệ hoặc đã hết hạn")
    refresh = new_token()
    device = Device(child_id=code.child_id, fingerprint_hash=sha256_hex(body.fingerprint),
                    refresh_hash=sha256_hex(refresh))
    code.used_at = clock.now()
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
    device = db.get(Device, body.device_id)
    if (device is None or device.revoked_at is not None
            or not hmac.compare_digest(device.refresh_hash, sha256_hex(body.refresh_token))):
        raise HTTPException(401, "Refresh token không hợp lệ")
    refresh = new_token()
    device.refresh_hash = sha256_hex(refresh)
    db.commit()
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
