from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ogk.server import audit, clock
from ogk.server.db import get_db
from ogk.server.deps import allow_child_or_parent, client_ip, current_device, get_owned_child, require_csrf
from ogk.server.models import AuditLog, Child, ChildRequest, Command, DailyUsage, Device, Event, Parent

router = APIRouter(tags=["reports"])

_VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def _build_report(db: Session, child_id: int, days: int) -> dict:
    today_vn = clock.now().astimezone(_VN_TZ).date()
    start_day = today_vn - timedelta(days=days - 1)
    day_strs = [(start_day + timedelta(days=i)).isoformat() for i in range(days)]

    usage_rows = db.execute(
        select(DailyUsage.day, func.sum(DailyUsage.used_sec))
        .where(DailyUsage.child_id == child_id, DailyUsage.day >= day_strs[0], DailyUsage.day <= day_strs[-1])
        .group_by(DailyUsage.day)
    )
    by_day = {day: sec or 0 for day, sec in usage_rows}
    daily = [{"day": d, "minutes": round(by_day.get(d, 0) / 60)} for d in day_strs]

    # Theo tuần ISO (thứ Hai đầu tuần); báo cáo < 14 ngày chỉ hiện tuần hiện tại
    monday = lambda d: d - timedelta(days=d.weekday())
    first_monday = monday(start_day) if days >= 14 else monday(today_vn)
    week_rows = db.execute(
        select(DailyUsage.day, func.sum(DailyUsage.used_sec))
        .where(DailyUsage.child_id == child_id, DailyUsage.day >= first_monday.isoformat(),
               DailyUsage.day <= today_vn.isoformat())
        .group_by(DailyUsage.day)
    )
    week_sec: dict = {}
    for day, sec in week_rows:
        m = monday(datetime.strptime(day, "%Y-%m-%d").date())
        week_sec[m] = week_sec.get(m, 0) + (sec or 0)
    weekly = []
    m = first_monday
    while m <= today_vn:
        iso = m.isocalendar()
        weekly.append({"week": f"{iso[0]}-W{iso[1]:02d}", "start": m.isoformat(),
                       "minutes": round(week_sec.get(m, 0) / 60)})
        m += timedelta(days=7)

    start_utc = datetime.combine(start_day, time.min, tzinfo=_VN_TZ).astimezone(timezone.utc)
    end_utc = datetime.combine(today_vn + timedelta(days=1), time.min, tzinfo=_VN_TZ).astimezone(timezone.utc)
    win = (Event.child_id == child_id, Event.ts >= start_utc, Event.ts < end_utc)

    total_sec = func.sum(Event.duration_sec)
    app_rows = db.execute(
        select(Event.subject, total_sec.label("sec"))
        .where(*win, Event.type.in_(("app_stop", "app_start")))
        .group_by(Event.subject)
        .having(total_sec > 0)
        .order_by(total_sec.desc(), Event.subject.asc())
        .limit(10)
    )
    top_apps = [{"name": name, "minutes": round(sec / 60)} for name, sec in app_rows]

    cnt = func.count()
    domain_rows = db.execute(
        select(Event.subject, cnt.label("c"))
        .where(*win, Event.type == "domain_query")
        .group_by(Event.subject)
        .order_by(cnt.desc(), Event.subject.asc())
        .limit(10)
    )
    top_domains = [{"domain": domain, "count": c} for domain, c in domain_rows]

    blocked_apps = db.scalar(select(func.count()).select_from(Event).where(*win, Event.type == "blocked_app")) or 0
    blocked_domains = db.scalar(select(func.count()).select_from(Event).where(*win, Event.type == "blocked_domain")) or 0
    pending_requests = db.scalar(
        select(func.count()).select_from(ChildRequest)
        .where(ChildRequest.child_id == child_id, ChildRequest.status == "pending")
    ) or 0

    return {
        "daily": daily,
        "weekly": weekly,
        "top_apps": top_apps,
        "top_domains": top_domains,
        "blocked": {"apps": blocked_apps, "domains": blocked_domains},
        "pending_requests": pending_requests,
    }


@router.get("/device/report")
def device_report(days: int = Query(7, ge=1, le=7), device: Device = Depends(current_device),
                  db: Session = Depends(get_db)):
    return _build_report(db, device.child_id, days)


@router.get("/children/{child_id}/report")
def child_report(child_id: int, days: int = Query(7, ge=1, le=90),
                 child: Child = Depends(allow_child_or_parent), db: Session = Depends(get_db)):
    return _build_report(db, child.id, days)


@router.get("/device/audit")
def device_audit(limit: int = Query(50, ge=1, le=200), before_id: int | None = None,
                 device: Device = Depends(current_device), db: Session = Depends(get_db)):
    q = select(AuditLog).where(AuditLog.child_id == device.child_id)
    if before_id is not None:
        q = q.where(AuditLog.id < before_id)
    rows = db.scalars(q.order_by(AuditLog.id.desc()).limit(limit))
    return [{"id": a.id, "ts": a.ts, "actor": a.actor, "action": a.action,
             "old_json": a.old_json, "new_json": a.new_json} for a in rows]


@router.delete("/children/{child_id}/data")
def delete_child_data(child_id: int, request: Request, parent: Parent = Depends(require_csrf),
                      db: Session = Depends(get_db)):
    child = get_owned_child(db, parent, child_id)
    db.execute(delete(Event).where(Event.child_id == child.id))
    db.execute(delete(ChildRequest).where(ChildRequest.child_id == child.id))
    db.execute(delete(DailyUsage).where(DailyUsage.child_id == child.id))
    for d in db.scalars(select(Device).where(Device.child_id == child.id, Device.revoked_at.is_(None))):
        d.quota_used_sec = 0
        db.add(Command(device_id=d.id, kind="wipe", arg=0))
    audit.record(db, action="child_data_deleted", ip=client_ip(request), parent_id=parent.id, child_id=child.id)
    db.commit()
    return {"deleted": True}
