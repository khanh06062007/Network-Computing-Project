import hmac
from datetime import timedelta

import jwt

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ogk.server import clock
from ogk.server.db import get_db
from ogk.server.config import Settings
from ogk.server.models import Child, Device, Parent, WebSession
from ogk.server.security import sha256_hex

SESSION_COOKIE = "ogk_session"


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def current_session(request: Request, db: Session = Depends(get_db)) -> WebSession:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Chưa đăng nhập")
    ws = db.scalar(select(WebSession).where(WebSession.token_hash == sha256_hex(token)))
    if ws is None or ws.expires_at <= clock.now():
        raise HTTPException(401, "Phiên đã hết hạn")
    request.state.web_session = ws
    return ws


def current_parent(request: Request, db: Session = Depends(get_db)) -> Parent:
    ws = current_session(request, db)
    if ws.role == "child-view":
        raise HTTPException(403, "Không có quyền phụ huynh")
    parent = db.get(Parent, ws.parent_id)
    if parent is None:
        raise HTTPException(401, "Phiên không hợp lệ")
    if parent.role != "parent":
        raise HTTPException(403, "Chỉ tài khoản phụ huynh mới có quyền")
    return parent


def current_admin(request: Request, db: Session = Depends(get_db)) -> Parent:
    ws = current_session(request, db)
    if ws.role != "admin":
        raise HTTPException(403, "Yêu cầu quyền quản trị")
    parent = db.get(Parent, ws.parent_id)
    if parent is None or parent.role != "admin":
        raise HTTPException(403, "Yêu cầu quyền quản trị")
    return parent


def allow_child_or_parent(child_id: int, request: Request, db: Session = Depends(get_db)) -> Child:
    ws = current_session(request, db)
    if ws.role == "child-view":
        if ws.child_id != child_id:
            raise HTTPException(403, "Không có quyền xem dữ liệu trẻ khác")
        child = db.get(Child, child_id)
        if child is None:
            raise HTTPException(404, "Không tìm thấy")
        return child
    parent = current_parent(request, db)
    return get_owned_child(db, parent, child_id)


async def _check_csrf(request: Request, ws: WebSession) -> None:
    sent = request.headers.get("X-CSRF-Token")
    if sent is None and request.headers.get("content-type", "").startswith(
            ("application/x-www-form-urlencoded", "multipart/form-data")):
        sent = (await request.form()).get("csrf_token")
    if not sent or not hmac.compare_digest(str(sent), ws.csrf_token):
        raise HTTPException(403, "CSRF token không hợp lệ")


async def require_session_csrf(request: Request, ws: WebSession = Depends(current_session)) -> WebSession:
    await _check_csrf(request, ws)
    return ws


async def require_csrf(request: Request, parent: Parent = Depends(current_parent)) -> Parent:
    await _check_csrf(request, request.state.web_session)
    return parent


def get_owned_child(db: Session, parent: Parent, child_id: int) -> Child:
    """Chống IDOR: quyền sở hữu kiểm tra ngay trong câu truy vấn."""
    child = db.scalar(select(Child).where(Child.id == child_id, Child.parent_id == parent.id))
    if child is None:
        raise HTTPException(404, "Không tìm thấy")
    return child


ACCESS_TTL = timedelta(minutes=15)


def issue_access_token(settings: Settings, device: Device) -> str:
    exp = clock.now() + ACCESS_TTL
    payload = {"sub": str(device.id), "child_id": device.child_id, "role": "device", "exp": int(exp.timestamp())}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def current_device(request: Request, db: Session = Depends(get_db)) -> Device:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(401, "Thiếu token thiết bị")
    try:
        # exp tự so với clock.now() để test giả lập được thời gian
        claims = jwt.decode(auth[7:], request.app.state.settings.jwt_secret, algorithms=["HS256"],
                            options={"verify_exp": False, "require": ["exp", "sub"]})
    except jwt.PyJWTError:
        raise HTTPException(401, "Token không hợp lệ")
    if claims.get("role") != "device" or claims["exp"] <= clock.now().timestamp():
        raise HTTPException(401, "Token hết hạn")
    device = db.get(Device, int(claims["sub"]))
    if device is None or device.revoked_at is not None:
        raise HTTPException(401, "Thiết bị đã bị gỡ")
    device.last_seen = clock.now()
    db.commit()
    return device


def get_owned_device(db: Session, parent: Parent, device_id: int) -> Device:
    device = db.scalar(select(Device).join(Child).where(Device.id == device_id, Child.parent_id == parent.id))
    if device is None:
        raise HTTPException(404, "Không tìm thấy")
    return device
