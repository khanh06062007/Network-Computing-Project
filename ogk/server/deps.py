import hmac

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ogk.server import clock
from ogk.server.db import get_db
from ogk.server.models import Child, Parent, WebSession
from ogk.server.security import sha256_hex

SESSION_COOKIE = "ogk_session"


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def current_parent(request: Request, db: Session = Depends(get_db)) -> Parent:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Chưa đăng nhập")
    ws = db.scalar(select(WebSession).where(WebSession.token_hash == sha256_hex(token)))
    if ws is None or ws.expires_at <= clock.now():
        raise HTTPException(401, "Phiên đã hết hạn")
    request.state.web_session = ws
    return db.get(Parent, ws.parent_id)


async def require_csrf(request: Request, parent: Parent = Depends(current_parent)) -> Parent:
    sent = request.headers.get("X-CSRF-Token")
    if sent is None and request.headers.get("content-type", "").startswith(
            ("application/x-www-form-urlencoded", "multipart/form-data")):
        sent = (await request.form()).get("csrf_token")
    if not sent or not hmac.compare_digest(str(sent), request.state.web_session.csrf_token):
        raise HTTPException(403, "CSRF token không hợp lệ")
    return parent


def get_owned_child(db: Session, parent: Parent, child_id: int) -> Child:
    """Chống IDOR: quyền sở hữu kiểm tra ngay trong câu truy vấn."""
    child = db.scalar(select(Child).where(Child.id == child_id, Child.parent_id == parent.id))
    if child is None:
        raise HTTPException(404, "Không tìm thấy")
    return child
