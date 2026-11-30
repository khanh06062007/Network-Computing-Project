"""Giao diện web quản lý phụ huynh & chế độ xem trẻ (Jinja2 + HTMX)."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ogk.common.policy import CATEGORIES, PolicyBody, default_policy_body
from ogk.server import audit, clock
from ogk.server.db import get_db
from ogk.server.deps import (
    SESSION_COOKIE,
    allow_child_or_parent,
    client_ip,
    current_parent,
    get_owned_child,
    get_owned_device,
    require_csrf,
    require_session_csrf,
)
from ogk.server.models import AuditLog, Child, ChildRequest, Command, DailyUsage, Device, Parent, PolicyVersion, WebSession
from ogk.server.routes_auth import LOCK_MINUTES, MAX_FAILURES, SESSION_HOURS, _DUMMY_HASH, ChildLoginIn, Credentials, Register
from ogk.server.routes_children import ChildAccessIn, ChildIn, set_child_access
from ogk.server.routes_devices import CommandIn, create_enroll_code, revoke_device
from ogk.server.routes_policy import _META, latest, publish_policy
from ogk.server.routes_reports import _build_report, delete_child_data
from ogk.server.routes_requests import DecideIn, decide_request
from ogk.server.security import hash_password, new_token, sha256_hex, verify_password

WEB_DIR = Path(__file__).resolve().parent
STATIC_DIR = WEB_DIR / "static"
TEMPLATES_DIR = WEB_DIR.parent / "templates"
_VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

CATEGORY_LABELS = {
    "education": "Giáo dục",
    "entertainment": "Giải trí",
    "social": "Mạng xã hội",
    "games": "Trò chơi",
    "inappropriate": "Không phù hợp",
    "uncategorized": "Chưa phân loại",
}

ACTION_LABELS = {
    "parent_registered": "Đăng ký tài khoản",
    "login": "Đăng nhập",
    "login_failed": "Đăng nhập thất bại",
    "child_login": "Trẻ đăng nhập xem",
    "logout": "Đăng xuất",
    "child_created": "Thêm hồ sơ trẻ",
    "child_access_set": "Đặt mật khẩu xem cho trẻ",
    "enroll_code_created": "Tạo mã ghép thiết bị",
    "device_enrolled": "Ghép thiết bị mới",
    "device_revoked": "Gỡ thiết bị",
    "policy_updated": "Cập nhật chính sách",
    "child_request": "Trẻ gửi yêu cầu",
    "request_decided": "Phụ huynh duyệt/từ chối yêu cầu",
    "child_data_deleted": "Xóa toàn bộ dữ liệu trẻ",
    "command_lock": "Gửi lệnh khóa máy",
    "command_unlock": "Gửi lệnh mở máy",
    "command_add_time": "Cộng thêm thời gian",
    "command_wipe": "Gửi lệnh xóa dữ liệu",
}

DAY_NAMES = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]


def _vn_time(dt) -> str:
    if dt is None:
        return "—"
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    if dt.tzinfo is None:  # SQLite trả naive = UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_VN_TZ).strftime("%d/%m/%Y %H:%M")


def _vn_short_day(day_str: str) -> str:
    parts = day_str.split("-")
    return f"{parts[2]}/{parts[1]}" if len(parts) == 3 else day_str


def _is_online(dt) -> bool:
    if dt is None:
        return False
    return (clock.now() - dt) <= timedelta(seconds=120)


def _jinja_env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(enabled_extensions=("html", "xml"), default_for_string=True, default=True),
    )
    env.filters["vn_time"] = _vn_time
    env.filters["vn_short_day"] = _vn_short_day
    env.filters["is_online"] = _is_online
    env.filters["mins"] = lambda sec: round((sec or 0) / 60)
    return env


templates = Jinja2Templates(env=_jinja_env())
router = APIRouter(tags=["web"])


def _optional_session(request: Request, db: Session) -> WebSession | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    ws = db.scalar(select(WebSession).where(WebSession.token_hash == sha256_hex(token)))
    if ws is None or ws.expires_at <= clock.now():
        return None
    request.state.web_session = ws
    return ws


def _base_ctx(request: Request, ws: WebSession | None = None, **extra) -> dict:
    ctx = {
        "request": request,
        "ws": ws,
        "csrf_token": ws.csrf_token if ws else "",
        "role": ws.role if ws else None,
        "is_child_view": bool(ws and ws.role == "child-view"),
        "category_labels": CATEGORY_LABELS,
        "action_labels": ACTION_LABELS,
        "categories": CATEGORIES,
        "day_names": DAY_NAMES,
    }
    ctx.update(extra)
    return ctx


def _render(name: str, request: Request, ws: WebSession | None = None, status_code: int = 200, **extra) -> HTMLResponse:
    return templates.TemplateResponse(request, name, _base_ctx(request, ws, **extra), status_code=status_code)


def _redirect(url: str, request: Request | None = None) -> Response:
    if request is not None and request.headers.get("HX-Request") == "true":
        return Response(status_code=200, headers={"HX-Redirect": url})
    return RedirectResponse(url, status_code=303)


def _require_parent_page(request: Request, db: Session) -> tuple[WebSession, Parent] | RedirectResponse:
    ws = _optional_session(request, db)
    if ws is None:
        return RedirectResponse("/web/login", status_code=303)
    if ws.role == "child-view":
        return RedirectResponse(f"/web/child/{ws.child_id}", status_code=303)
    parent = current_parent(request, db)
    return ws, parent


def _require_shared_page(child_id: int, request: Request, db: Session) -> tuple[WebSession, Child] | RedirectResponse:
    ws = _optional_session(request, db)
    if ws is None:
        target = "/web/child-login" if request.url.path.startswith("/web/child/") else "/web/login"
        return RedirectResponse(target, status_code=303)
    child = allow_child_or_parent(child_id, request, db)
    return ws, child


def _form_error(exc: ValidationError) -> str:
    errs = exc.errors()
    if not errs:
        return "Dữ liệu không hợp lệ"
    msg = errs[0].get("msg", "Dữ liệu không hợp lệ")
    return msg.replace("Value error, ", "")


def _parse_int(val: str | None, default: int = 0) -> int:
    try:
        return int((val or "").strip())
    except ValueError:
        return default


def _chart_max(daily: list[dict]) -> int:
    mx = max((d["minutes"] for d in daily), default=0)
    return max(mx, 10)


def _pending_count(db: Session, child_id: int) -> int:
    return int(db.scalar(
        select(func.count()).select_from(ChildRequest)
        .where(ChildRequest.child_id == child_id, ChildRequest.status == "pending")
    ) or 0)


def _today_quota_min(pol_body: dict, now_vn: datetime) -> int:
    key = "weekend_quota_min" if now_vn.weekday() >= 5 else "weekday_quota_min"
    return int(pol_body.get(key) or 0)


def _children_summaries(db: Session, children: list[Child]) -> dict[int, dict]:
    """Tóm tắt trạng thái thiết bị, thời lượng hôm nay và yêu cầu chờ duyệt cho từng trẻ."""
    if not children:
        return {}
    cids = [c.id for c in children]
    now_vn = clock.now().astimezone(_VN_TZ)
    today_str = now_vn.date().isoformat()
    summaries = {
        cid: {
            "active_devices": 0,
            "online_devices": 0,
            "paused_devices": 0,
            "pending_requests": 0,
            "used_min": 0,
            "quota_min": 0,
            "pct": 0,
        }
        for cid in cids
    }
    for d in db.scalars(select(Device).where(Device.child_id.in_(cids), Device.revoked_at.is_(None))):
        st = summaries[d.child_id]
        st["active_devices"] += 1
        if _is_online(d.last_seen):
            st["online_devices"] += 1
        if d.last_status == "paused":
            st["paused_devices"] += 1

    for cid, cnt in db.execute(
        select(ChildRequest.child_id, func.count())
        .where(ChildRequest.child_id.in_(cids), ChildRequest.status == "pending")
        .group_by(ChildRequest.child_id)
    ):
        summaries[cid]["pending_requests"] = int(cnt or 0)

    for cid, sec in db.execute(
        select(DailyUsage.child_id, func.sum(DailyUsage.used_sec))
        .where(DailyUsage.child_id.in_(cids), DailyUsage.day == today_str)
        .group_by(DailyUsage.child_id)
    ):
        summaries[cid]["used_min"] = round((sec or 0) / 60)

    seen_pol: set[int] = set()
    for p in db.scalars(
        select(PolicyVersion)
        .where(PolicyVersion.child_id.in_(cids))
        .order_by(PolicyVersion.child_id, PolicyVersion.version.desc())
    ):
        if p.child_id in seen_pol:
            continue
        seen_pol.add(p.child_id)
        try:
            qmin = _today_quota_min(json.loads(p.body_json), now_vn)
        except Exception:
            qmin = 0
        st = summaries[p.child_id]
        st["quota_min"] = qmin
        st["pct"] = min(100, round(st["used_min"] * 100 / qmin)) if qmin > 0 else (100 if st["used_min"] > 0 else 0)
    return summaries


def _sidebar_children(db: Session, ws: WebSession | None) -> list[dict]:
    """Danh sách trẻ gọn cho thanh điều hướng bên trái (chỉ nạp ở phiên phụ huynh)."""
    if ws is None or ws.role != "parent":
        return []
    kids = list(db.scalars(select(Child).where(Child.parent_id == ws.parent_id).order_by(Child.id)))
    if not kids:
        return []
    cids = [c.id for c in kids]
    dev_map: dict[int, dict[str, bool]] = {cid: {"online": False, "paused": False} for cid in cids}
    for d in db.scalars(select(Device).where(Device.child_id.in_(cids), Device.revoked_at.is_(None))):
        info = dev_map[d.child_id]
        if _is_online(d.last_seen):
            info["online"] = True
        if d.last_status == "paused":
            info["paused"] = True
    return [
        {"id": c.id, "name": c.name, "online": dev_map[c.id]["online"], "paused": dev_map[c.id]["paused"]}
        for c in kids
    ]


@router.get("/", include_in_schema=False)
def root_redirect(request: Request, db: Session = Depends(get_db)):
    ws = _optional_session(request, db)
    if ws is None:
        return RedirectResponse("/web/login", status_code=303)
    if ws.role == "child-view":
        return RedirectResponse(f"/web/child/{ws.child_id}", status_code=303)
    if ws.role == "parent":
        return RedirectResponse("/web/children", status_code=303)
    return RedirectResponse("/web/login", status_code=303)


# --- Đăng nhập / Đăng ký / Đăng xuất ---


@router.get("/web/login", response_class=HTMLResponse)
def login_page(request: Request, registered: int = 0, db: Session = Depends(get_db)):
    ws = _optional_session(request, db)
    if ws is not None:
        return RedirectResponse(f"/web/child/{ws.child_id}" if ws.role == "child-view" else "/web/children", status_code=303)
    notice = "Đăng ký thành công, vui lòng đăng nhập." if registered else ""
    return _render("login.html", request, notice=notice)


@router.post("/web/login")
async def login_submit(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    email = str(form.get("email", ""))
    password = str(form.get("password", ""))
    if not request.app.state.login_limiter.hit(client_ip(request)):
        return _render("login.html", request, status_code=429, email=email,
                       error="Thử quá nhiều lần, vui lòng đợi.")
    try:
        creds = Credentials(email=email, password=password)
    except ValidationError:
        return _render("login.html", request, status_code=422, email=email, error="Email hoặc mật khẩu không hợp lệ.")

    ip, now = client_ip(request), clock.now()
    p = db.scalar(select(Parent).where(Parent.email == creds.email))
    if p is not None and p.locked_until and p.locked_until > now:
        return _render("login.html", request, status_code=423, email=email,
                       error="Tài khoản tạm khóa 15 phút do nhập sai nhiều lần.")
    if not verify_password(creds.password, p.password_hash if p else _DUMMY_HASH) or p is None:
        if p is not None:
            n = db.scalar(update(Parent).where(Parent.id == p.id)
                          .values(failed_logins=Parent.failed_logins + 1).returning(Parent.failed_logins))
            if n >= MAX_FAILURES:
                db.execute(update(Parent).where(Parent.id == p.id)
                           .values(locked_until=now + timedelta(minutes=LOCK_MINUTES), failed_logins=0))
        audit.record(db, action="login_failed", ip=ip, parent_id=p.id if p else None)
        db.commit()
        return _render("login.html", request, status_code=401, email=email,
                       error="Email hoặc mật khẩu không đúng.")

    p.failed_logins, p.locked_until = 0, None
    token, csrf = new_token(), new_token()
    db.add(WebSession(token_hash=sha256_hex(token), parent_id=p.id, role=p.role, csrf_token=csrf,
                      expires_at=now + timedelta(hours=SESSION_HOURS)))
    audit.record(db, action="login", actor=p.role, ip=ip, parent_id=p.id)
    db.commit()
    resp = RedirectResponse("/web/children", status_code=303)
    resp.set_cookie(SESSION_COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True,
                    secure=request.app.state.settings.cookie_secure, samesite="lax")
    return resp


@router.get("/web/register", response_class=HTMLResponse)
def register_page(request: Request):
    return _render("register.html", request)


@router.post("/web/register")
async def register_submit(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    email = str(form.get("email", ""))
    password = str(form.get("password", ""))
    if not request.app.state.login_limiter.hit(client_ip(request)):
        return _render("register.html", request, status_code=429, email=email,
                       error="Thử quá nhiều lần, vui lòng đợi.")
    try:
        body = Register(email=email, password=password)
    except ValidationError:
        return _render("register.html", request, status_code=422, email=email,
                       error="Email không hợp lệ hoặc mật khẩu phải từ 10 ký tự trở lên.")

    if db.scalar(select(Parent).where(Parent.email == body.email)):
        return _render("register.html", request, status_code=409, email=email,
                       error="Email này đã được đăng ký.")
    p = Parent(email=body.email, password_hash=hash_password(body.password))
    db.add(p)
    db.flush()
    audit.record(db, action="parent_registered", ip=client_ip(request), parent_id=p.id, new={"email": p.email})
    db.commit()
    return RedirectResponse("/web/login?registered=1", status_code=303)


@router.get("/web/child-login", response_class=HTMLResponse)
def child_login_page(request: Request):
    return _render("child_login.html", request)


@router.post("/web/child-login")
async def child_login_submit(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    child_id_raw = str(form.get("child_id", "")).strip()
    password = str(form.get("password", ""))
    if not request.app.state.login_limiter.hit(client_ip(request)):
        return _render("child_login.html", request, status_code=429, child_id=child_id_raw,
                       error="Thử quá nhiều lần, vui lòng đợi.")
    try:
        body = ChildLoginIn(child_id=int(child_id_raw), password=password)
    except (ValueError, ValidationError):
        return _render("child_login.html", request, status_code=422, child_id=child_id_raw,
                       error="Mã trẻ phải là số nguyên.")

    ip, now = client_ip(request), clock.now()
    child = db.get(Child, body.child_id)
    hashed = child.child_password_hash if (child is not None and child.child_password_hash) else _DUMMY_HASH
    ok = verify_password(body.password, hashed)
    if child is None or not child.child_password_hash or not ok:
        return _render("child_login.html", request, status_code=401, child_id=child_id_raw,
                       error="Mã trẻ hoặc mật khẩu không đúng.")

    token, csrf = new_token(), new_token()
    db.add(WebSession(token_hash=sha256_hex(token), parent_id=child.parent_id, role="child-view",
                      child_id=child.id, csrf_token=csrf, expires_at=now + timedelta(hours=SESSION_HOURS)))
    audit.record(db, action="child_login", actor="child-view", ip=ip, parent_id=child.parent_id, child_id=child.id)
    db.commit()
    resp = RedirectResponse(f"/web/child/{child.id}", status_code=303)
    resp.set_cookie(SESSION_COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True,
                    secure=request.app.state.settings.cookie_secure, samesite="lax")
    return resp


@router.post("/web/logout")
def logout_submit(request: Request, ws: WebSession = Depends(require_session_csrf), db: Session = Depends(get_db)):
    db.delete(db.merge(ws))
    audit.record(db, action="logout", actor=ws.role, ip=client_ip(request),
                 parent_id=ws.parent_id, child_id=ws.child_id)
    db.commit()
    resp = _redirect("/web/login", request)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


# --- Danh sách trẻ & Chi tiết trẻ ---


@router.get("/web/children", response_class=HTMLResponse)
def children_list_page(request: Request, db: Session = Depends(get_db)):
    auth = _require_parent_page(request, db)
    if isinstance(auth, RedirectResponse):
        return auth
    ws, parent = auth
    children = list(db.scalars(select(Child).where(Child.parent_id == parent.id).order_by(Child.id)))
    return _render("children.html", request, ws, parent=parent, children=children,
                   summaries=_children_summaries(db, children),
                   sidebar_children=_sidebar_children(db, ws),
                   default_year=clock.now().astimezone(_VN_TZ).year - 9)


@router.post("/web/children")
async def create_child_submit(request: Request, parent: Parent = Depends(require_csrf), db: Session = Depends(get_db)):
    ws = request.state.web_session
    form = await request.form()
    name = str(form.get("name", "")).strip()
    birth_year_raw = str(form.get("birth_year", "")).strip()
    try:
        body = ChildIn(name=name, birth_year=int(birth_year_raw))
    except (ValueError, ValidationError) as exc:
        children = list(db.scalars(select(Child).where(Child.parent_id == parent.id).order_by(Child.id)))
        err = _form_error(exc) if isinstance(exc, ValidationError) else "Năm sinh không hợp lệ."
        return _render("children.html", request, ws, status_code=422, parent=parent,
                       children=children, summaries=_children_summaries(db, children),
                       sidebar_children=_sidebar_children(db, ws),
                       default_year=clock.now().astimezone(_VN_TZ).year - 9, error=err)

    child = Child(parent_id=parent.id, name=body.name, birth_year=body.birth_year)
    db.add(child)
    db.flush()
    publish_policy(db, child, default_policy_body(), request.app.state.signing_key)
    audit.record(db, action="child_created", ip=client_ip(request), parent_id=parent.id, child_id=child.id,
                 new={"id": child.id, "name": child.name, "birth_year": child.birth_year})
    db.commit()
    return RedirectResponse(f"/web/children/{child.id}", status_code=303)


@router.get("/web/children/{child_id}", response_class=HTMLResponse)
def child_detail_page(child_id: int, request: Request, code: str = "", access_ok: int = 0, wiped: int = 0,
                      db: Session = Depends(get_db)):
    auth = _require_parent_page(request, db)
    if isinstance(auth, RedirectResponse):
        return auth
    ws, parent = auth
    child = get_owned_child(db, parent, child_id)
    devices = list(db.scalars(select(Device).where(Device.child_id == child.id).order_by(Device.id)))
    active_devs = [d for d in devices if d.revoked_at is None]
    online_count = sum(1 for d in active_devs if _is_online(d.last_seen))
    now_vn = clock.now().astimezone(_VN_TZ)
    today_used_sec = db.scalar(
        select(func.sum(DailyUsage.used_sec))
        .where(DailyUsage.child_id == child.id, DailyUsage.day == now_vn.date().isoformat())
    ) or 0
    today_used_min = round(today_used_sec / 60)
    pending_num = _pending_count(db, child.id)
    pol = latest(db, child.id)
    today_quota_min = _today_quota_min(json.loads(pol.body_json), now_vn) if pol else 0
    today_pct = min(100, round(today_used_min * 100 / today_quota_min)) if today_quota_min > 0 else (100 if today_used_min > 0 else 0)
    notice = ""
    if wiped:
        notice = "Đã xóa toàn bộ nhật ký sử dụng và gửi lệnh xóa dữ liệu xuống thiết bị."
    elif access_ok:
        notice = "Đã cập nhật mật khẩu chế độ xem cho trẻ."
    return _render("child_detail.html", request, ws, child=child, devices=devices, enroll_code=code,
                   pending_count=pending_num, active_count=len(active_devs), online_count=online_count,
                   today_used_min=today_used_min, today_quota_min=today_quota_min, today_pct=today_pct,
                   policy_version=pol.version if pol else 0, sidebar_children=_sidebar_children(db, ws),
                   notice=notice, now=clock.now())


@router.post("/web/children/{child_id}/enroll-codes")
def create_enroll_code_web(child_id: int, request: Request, parent: Parent = Depends(require_csrf),
                           db: Session = Depends(get_db)):
    ws = request.state.web_session
    res = create_enroll_code(child_id, request, parent, db)
    if request.headers.get("HX-Request") == "true":
        return _render("partials/enroll_code.html", request, ws, code=res)
    return RedirectResponse(f"/web/children/{child_id}?code={res['code']}", status_code=303)


@router.post("/web/children/{child_id}/child-access")
async def set_child_access_web(child_id: int, request: Request, parent: Parent = Depends(require_csrf),
                               db: Session = Depends(get_db)):
    ws = request.state.web_session
    child = get_owned_child(db, parent, child_id)
    form = await request.form()
    password = str(form.get("password", ""))
    try:
        body = ChildAccessIn(password=password)
    except ValidationError:
        devices = list(db.scalars(select(Device).where(Device.child_id == child.id).order_by(Device.id)))
        active_devs = [d for d in devices if d.revoked_at is None]
        return _render("child_detail.html", request, ws, status_code=422, child=child, devices=devices,
                       error="Mật khẩu xem của trẻ phải từ 6 ký tự trở lên.",
                       pending_count=_pending_count(db, child.id),
                       active_count=len(active_devs),
                       online_count=sum(1 for d in active_devs if _is_online(d.last_seen)),
                       today_used_min=0, today_quota_min=0, today_pct=0,
                       sidebar_children=_sidebar_children(db, ws),
                       policy_version=latest(db, child.id).version, now=clock.now())
    set_child_access(child_id, body, request, parent, db)
    return RedirectResponse(f"/web/children/{child.id}?access_ok=1", status_code=303)


@router.post("/web/devices/{device_id}/command")
async def send_device_command_web(device_id: int, request: Request, parent: Parent = Depends(require_csrf),
                                  db: Session = Depends(get_db)):
    ws = request.state.web_session
    device = get_owned_device(db, parent, device_id)
    form = await request.form()
    kind = str(form.get("kind", "")).strip()
    arg = _parse_int(form.get("arg"), 15 if kind == "add_time" else 0)
    try:
        body = CommandIn(kind=kind, arg=arg)
    except ValidationError as exc:
        raise HTTPException(422, _form_error(exc))
    cmd = Command(device_id=device.id, kind=body.kind, arg=body.arg)
    db.add(cmd)
    audit.record(db, action=f"command_{body.kind}", ip=client_ip(request), parent_id=parent.id,
                 child_id=device.child_id, new={"device_id": device.id, "arg": body.arg})
    db.commit()
    msg = {"lock": "Đã gửi lệnh khóa", "unlock": "Đã gửi lệnh mở khóa",
           "add_time": f"Đã gửi +{body.arg} phút"}.get(body.kind, "Đã gửi lệnh")
    if request.headers.get("HX-Request") == "true":
        return _render("partials/device_row.html", request, ws, d=device, cmd_msg=msg, now=clock.now())
    return RedirectResponse(f"/web/children/{device.child_id}", status_code=303)


@router.post("/web/children/{child_id}/command-all")
async def command_all_devices_web(child_id: int, request: Request, parent: Parent = Depends(require_csrf),
                                  db: Session = Depends(get_db)):
    ws = request.state.web_session
    child = get_owned_child(db, parent, child_id)
    form = await request.form()
    kind = str(form.get("kind", "")).strip()
    arg = _parse_int(form.get("arg"), 15 if kind == "add_time" else 0)
    try:
        body = CommandIn(kind=kind, arg=arg)
    except ValidationError as exc:
        raise HTTPException(422, _form_error(exc))

    devices = list(db.scalars(select(Device).where(Device.child_id == child.id).order_by(Device.id)))
    active = [d for d in devices if d.revoked_at is None]
    for d in active:
        db.add(Command(device_id=d.id, kind=body.kind, arg=body.arg))
        audit.record(db, action=f"command_{body.kind}", ip=client_ip(request), parent_id=parent.id,
                     child_id=child.id, new={"device_id": d.id, "arg": body.arg})
    db.commit()
    if request.headers.get("HX-Request") == "true":
        return _render("partials/devices_list.html", request, ws, child=child, devices=devices,
                       cmd_msg=f"Đã gửi lệnh tới {len(active)} thiết bị.", now=clock.now())
    return RedirectResponse(f"/web/children/{child.id}", status_code=303)


@router.post("/web/devices/{device_id}/revoke")
def revoke_device_web(device_id: int, request: Request, parent: Parent = Depends(require_csrf),
                      db: Session = Depends(get_db)):
    ws = request.state.web_session
    revoke_device(device_id, request, parent, db)
    device = db.get(Device, device_id)
    if request.headers.get("HX-Request") == "true":
        return _render("partials/device_row.html", request, ws, d=device, cmd_msg="Đã gỡ thiết bị", now=clock.now())
    return RedirectResponse(f"/web/children/{device.child_id}", status_code=303)


@router.post("/web/children/{child_id}/delete-data")
def delete_child_data_web(child_id: int, request: Request, parent: Parent = Depends(require_csrf),
                          db: Session = Depends(get_db)):
    delete_child_data(child_id, request, parent, db)
    return _redirect(f"/web/children/{child_id}?wiped=1", request)


# --- Sửa chính sách ---


@router.get("/web/children/{child_id}/policy", response_class=HTMLResponse)
def policy_page(child_id: int, request: Request, saved: int = 0, db: Session = Depends(get_db)):
    auth = _require_parent_page(request, db)
    if isinstance(auth, RedirectResponse):
        return auth
    ws, parent = auth
    child = get_owned_child(db, parent, child_id)
    row = latest(db, child.id)
    pol = json.loads(row.body_json)
    notice = f"Đã lưu và ký chính sách phiên bản #{row.version}." if saved else ""
    return _render("policy.html", request, ws, child=child, pol=pol, version=row.version,
                   pending_count=_pending_count(db, child.id),
                   sidebar_children=_sidebar_children(db, ws), notice=notice)


@router.post("/web/children/{child_id}/policy")
async def policy_submit(child_id: int, request: Request, parent: Parent = Depends(require_csrf),
                        db: Session = Depends(get_db)):
    ws = request.state.web_session
    child = get_owned_child(db, parent, child_id)
    row = latest(db, child.id)
    prev = json.loads(row.body_json)
    form = await request.form()

    schedule = [str(form.get(f"schedule_{i}", "")).strip() for i in range(7)]
    cat_actions = {}
    cat_budgets = {}
    for cat in CATEGORIES:
        act = str(form.get(f"cat_action_{cat}", "allow")).strip()
        cat_actions[cat] = act
        b_raw = str(form.get(f"cat_budget_{cat}", "")).strip()
        if b_raw:
            cat_budgets[cat] = _parse_int(b_raw, -1)

    app_rules = []
    for name, sha, act, cat in zip(
        form.getlist("app_name"), form.getlist("app_sha256"),
        form.getlist("app_action"), form.getlist("app_category"),
    ):
        n = str(name).strip()
        if not n:
            continue
        s_val = str(sha).strip().lower() or None
        c_val = str(cat).strip() or None
        app_rules.append({"name": n, "sha256": s_val, "action": str(act).strip() or "block", "category": c_val})

    domain_rules = []
    for dom, act in zip(form.getlist("domain_name"), form.getlist("domain_action")):
        d = str(dom).strip()
        if not d:
            continue
        domain_rules.append({"domain": d, "action": str(act).strip() or "block"})

    school_raw = str(form.get("school_domains", ""))
    school_domains = [line.strip().lower().strip(".") for line in school_raw.splitlines() if line.strip()]

    raw_body = {
        "weekday_quota_min": _parse_int(form.get("weekday_quota_min"), -1),
        "weekend_quota_min": _parse_int(form.get("weekend_quota_min"), -1),
        "offline_grace_days": _parse_int(form.get("offline_grace_days"), 7),
        "safesearch": form.get("safesearch") in ("on", "true", "1"),
        "schedule": schedule,
        "category_actions": cat_actions,
        "category_budgets_min": cat_budgets,
        "app_rules": app_rules,
        "domain_rules": domain_rules,
        "school_domains": school_domains,
    }
    try:
        body = PolicyBody.model_validate(raw_body)
    except ValidationError as exc:
        return _render("policy.html", request, ws, status_code=422, child=child, pol=raw_body,
                       version=row.version, pending_count=_pending_count(db, child.id),
                       sidebar_children=_sidebar_children(db, ws),
                       error=f"Lỗi dữ liệu chính sách: {_form_error(exc)}")

    publish_policy(db, child, body, request.app.state.signing_key)
    audit.record(db, action="policy_updated", ip=client_ip(request), parent_id=parent.id, child_id=child.id,
                 old={k: v for k, v in prev.items() if k not in _META}, new=body.model_dump(mode="json"))
    db.commit()
    return RedirectResponse(f"/web/children/{child.id}/policy?saved=1", status_code=303)


# --- Yêu cầu của trẻ ---


@router.get("/web/children/{child_id}/requests", response_class=HTMLResponse)
def requests_page(child_id: int, request: Request, status: str = "", db: Session = Depends(get_db)):
    auth = _require_shared_page(child_id, request, db)
    if isinstance(auth, RedirectResponse):
        return auth
    ws, child = auth
    q = select(ChildRequest).where(ChildRequest.child_id == child.id)
    if status in ("pending", "approved", "denied"):
        q = q.where(ChildRequest.status == status)
    reqs = list(db.scalars(q.order_by(ChildRequest.id.desc())))
    pending_num = 0 if ws.role == "child-view" else _pending_count(db, child.id)
    return _render("requests.html", request, ws, child=child, reqs=reqs, status_filter=status,
                   pending_count=pending_num, sidebar_children=_sidebar_children(db, ws))


@router.post("/web/requests/{request_id}/decide")
async def decide_request_web(request_id: int, request: Request, parent: Parent = Depends(require_csrf),
                             db: Session = Depends(get_db)):
    ws = request.state.web_session
    form = await request.form()
    approve = str(form.get("approve", "")).lower() in ("true", "1", "yes", "on")
    response_txt = str(form.get("response", "")).strip()
    minutes = _parse_int(form.get("minutes"), 15)
    try:
        body = DecideIn(approve=approve, response=response_txt, minutes=minutes)
    except ValidationError as exc:
        raise HTTPException(422, _form_error(exc))

    decide_request(request_id, body, request, parent, db)
    req = db.get(ChildRequest, request_id)
    if request.headers.get("HX-Request") == "true":
        return _render("partials/request_item.html", request, ws, req=req)
    return RedirectResponse(f"/web/children/{req.child_id}/requests", status_code=303)


# --- Báo cáo & Nhật ký kiểm toán ---


@router.get("/web/children/{child_id}/report", response_class=HTMLResponse)
def report_page(child_id: int, request: Request, days: int = Query(7, ge=1, le=90), db: Session = Depends(get_db)):
    auth = _require_shared_page(child_id, request, db)
    if isinstance(auth, RedirectResponse):
        return auth
    ws, child = auth
    rep = _build_report(db, child.id, days)
    total_min = sum(d["minutes"] for d in rep["daily"])
    return _render("report.html", request, ws, child=child, days=days, report=rep,
                   total_min=total_min, chart_max=_chart_max(rep["daily"]),
                   week_max=_chart_max(rep["weekly"]), pending_count=rep["pending_requests"],
                   sidebar_children=_sidebar_children(db, ws))


@router.get("/web/children/{child_id}/audit", response_class=HTMLResponse)
def audit_page(child_id: int, request: Request, limit: int = Query(50, ge=1, le=200),
               before_id: int | None = None, db: Session = Depends(get_db)):
    auth = _require_shared_page(child_id, request, db)
    if isinstance(auth, RedirectResponse):
        return auth
    ws, child = auth
    q = select(AuditLog).where(AuditLog.child_id == child.id)
    if before_id is not None:
        q = q.where(AuditLog.id < before_id)
    rows = list(db.scalars(q.order_by(AuditLog.id.desc()).limit(limit + 1)))
    next_before = rows[limit - 1].id if len(rows) > limit else None
    rows = rows[:limit]
    pending_num = 0 if ws.role == "child-view" else _pending_count(db, child.id)
    return _render("audit.html", request, ws, child=child, rows=rows, limit=limit,
                   next_before=next_before, pending_count=pending_num,
                   sidebar_children=_sidebar_children(db, ws))


# --- Giao diện chế độ trẻ (child-view): "Hôm nay em đã dùng gì" ---


@router.get("/web/child/{child_id}", response_class=HTMLResponse)
def child_view_page(child_id: int, request: Request, db: Session = Depends(get_db)):
    auth = _require_shared_page(child_id, request, db)
    if isinstance(auth, RedirectResponse):
        return auth
    ws, child = auth
    rep_today = _build_report(db, child.id, 1)
    rep_week = _build_report(db, child.id, 7)
    pol = json.loads(latest(db, child.id).body_json)
    weekday_vn = clock.now().astimezone(_VN_TZ).weekday()
    quota_min = pol["weekend_quota_min"] if weekday_vn >= 5 else pol["weekday_quota_min"]
    used_min = rep_today["daily"][0]["minutes"] if rep_today["daily"] else 0
    pct = min(100, round(used_min * 100 / quota_min)) if quota_min > 0 else 100
    remaining_min = max(0, quota_min - used_min)
    return _render("child_view.html", request, ws, child=child, rep_today=rep_today, rep_week=rep_week,
                   quota_min=quota_min, used_min=used_min, remaining_min=remaining_min, pct=pct,
                   chart_max=_chart_max(rep_week["daily"]),
                   sidebar_children=_sidebar_children(db, ws))
