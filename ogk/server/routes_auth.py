from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ogk.server import audit, clock
from ogk.server.db import get_db
from ogk.server.deps import SESSION_COOKIE, client_ip, current_session, require_session_csrf
from ogk.server.models import Child, Parent, WebSession
from ogk.server.security import hash_password, new_token, sha256_hex, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])

SESSION_HOURS = 12
MAX_FAILURES = 5
LOCK_MINUTES = 15
# Băm giả để email không tồn tại tốn cùng thời gian như email có thật (chống dò tài khoản qua thời gian)
_DUMMY_HASH = hash_password("khong-phai-mat-khau-that")


class Credentials(BaseModel):
    email: str = Field(pattern=r"^\s*[^@\s]+@[^@\s]+\.[^@\s]+\s*$", max_length=254)
    password: str = Field(max_length=256)

    @field_validator("email")
    @classmethod
    def _norm(cls, v: str) -> str:
        return v.strip().lower()


class Register(Credentials):
    password: str = Field(min_length=10, max_length=256)


class ChildLoginIn(BaseModel):
    child_id: int
    password: str = Field(max_length=256)


def _rate_limit(request: Request) -> None:
    if not request.app.state.login_limiter.hit(client_ip(request)):
        raise HTTPException(429, "Thử quá nhiều lần, vui lòng đợi")


@router.post("/register", status_code=201)
def register(body: Register, request: Request, db: Session = Depends(get_db)):
    _rate_limit(request)
    if db.scalar(select(Parent).where(Parent.email == body.email)):
        raise HTTPException(409, "Email đã được đăng ký")
    p = Parent(email=body.email, password_hash=hash_password(body.password))
    db.add(p)
    db.flush()
    audit.record(db, action="parent_registered", ip=client_ip(request), parent_id=p.id, new={"email": p.email})
    db.commit()
    return {"id": p.id}


@router.post("/login")
def login(body: Credentials, request: Request, response: Response, db: Session = Depends(get_db)):
    _rate_limit(request)
    ip, now = client_ip(request), clock.now()
    p = db.scalar(select(Parent).where(Parent.email == body.email))
    if p is not None and p.locked_until and p.locked_until > now:
        raise HTTPException(423, "Tài khoản tạm khóa 15 phút do nhập sai nhiều lần")
    if not verify_password(body.password, p.password_hash if p else _DUMMY_HASH) or p is None:
        if p is not None:
            # tăng nguyên tử trong CSDL: các lần sai song song không ghi đè lẫn nhau
            n = db.scalar(update(Parent).where(Parent.id == p.id)
                          .values(failed_logins=Parent.failed_logins + 1).returning(Parent.failed_logins))
            if n >= MAX_FAILURES:
                db.execute(update(Parent).where(Parent.id == p.id)
                           .values(locked_until=now + timedelta(minutes=LOCK_MINUTES), failed_logins=0))
        audit.record(db, action="login_failed", ip=ip, parent_id=p.id if p else None)
        db.commit()
        raise HTTPException(401, "Email hoặc mật khẩu không đúng")

    p.failed_logins, p.locked_until = 0, None
    token, csrf = new_token(), new_token()
    db.add(WebSession(token_hash=sha256_hex(token), parent_id=p.id, role=p.role, csrf_token=csrf,
                      expires_at=now + timedelta(hours=SESSION_HOURS)))
    audit.record(db, action="login", actor=p.role, ip=ip, parent_id=p.id)
    db.commit()
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True,
                        secure=request.app.state.settings.cookie_secure, samesite="lax")
    return {"csrf_token": csrf, "role": p.role}


@router.post("/child-login")
def child_login(body: ChildLoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    _rate_limit(request)
    ip, now = client_ip(request), clock.now()
    child = db.get(Child, body.child_id)
    hashed = child.child_password_hash if (child is not None and child.child_password_hash) else _DUMMY_HASH
    ok = verify_password(body.password, hashed)
    if child is None or not child.child_password_hash or not ok:
        raise HTTPException(401, "Mã trẻ hoặc mật khẩu không đúng")
    token, csrf = new_token(), new_token()
    db.add(WebSession(token_hash=sha256_hex(token), parent_id=child.parent_id, role="child-view",
                      child_id=child.id, csrf_token=csrf, expires_at=now + timedelta(hours=SESSION_HOURS)))
    audit.record(db, action="child_login", actor="child-view", ip=ip, parent_id=child.parent_id, child_id=child.id)
    db.commit()
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True,
                        secure=request.app.state.settings.cookie_secure, samesite="lax")
    return {"csrf_token": csrf, "role": "child-view", "child_id": child.id}


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, ws: WebSession = Depends(require_session_csrf),
           db: Session = Depends(get_db)):
    db.delete(db.merge(ws))
    audit.record(db, action="logout", actor=ws.role, ip=client_ip(request),
                 parent_id=ws.parent_id, child_id=ws.child_id)
    db.commit()
    response.delete_cookie(SESSION_COOKIE)


@router.get("/me")
def me(ws: WebSession = Depends(current_session), db: Session = Depends(get_db)):
    if ws.role == "child-view":
        return {"id": ws.child_id, "child_id": ws.child_id, "email": None,
                "role": "child-view", "csrf_token": ws.csrf_token}
    p = db.get(Parent, ws.parent_id)
    if p is None:
        raise HTTPException(401, "Phiên không hợp lệ")
    return {"id": p.id, "email": p.email, "role": p.role, "csrf_token": ws.csrf_token}
