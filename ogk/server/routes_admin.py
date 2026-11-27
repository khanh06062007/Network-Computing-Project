from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ogk.server.db import get_db
from ogk.server.deps import current_admin
from ogk.server.models import Child, Device, Event, Parent

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/stats")
def stats(_admin: Parent = Depends(current_admin), db: Session = Depends(get_db)):
    parents = db.scalar(select(func.count()).select_from(Parent).where(Parent.role == "parent")) or 0
    children = db.scalar(select(func.count()).select_from(Child)) or 0
    devices = db.scalar(select(func.count()).select_from(Device)) or 0
    events = db.scalar(select(func.count()).select_from(Event)) or 0
    return {"parents": parents, "children": children, "devices": devices, "events": events}
