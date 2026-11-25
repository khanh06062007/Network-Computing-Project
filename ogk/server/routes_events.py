from datetime import timezone
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ogk.common.policy import EVENT_TYPES
from ogk.server.db import get_db
from ogk.server.deps import current_device
from ogk.server.models import Device, Event

router = APIRouter(tags=["events"])


class EventIn(BaseModel):
    event_id: UUID
    ts: AwareDatetime
    type: str
    # NT2: chỉ tên ứng dụng hoặc tên miền — mọi ký tự của URL (/ : ? =) đều bị từ chối
    subject: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9._ -]+$")
    duration_sec: int = Field(default=0, ge=0, le=86400)
    policy_id: int | None = None

    @field_validator("type")
    @classmethod
    def _type(cls, v: str) -> str:
        if v not in EVENT_TYPES:
            raise ValueError("loại sự kiện không hợp lệ")
        return v


class EventBatch(BaseModel):
    events: list[EventIn] = Field(min_length=1, max_length=500)


@router.post("/events")
def ingest_events(batch: EventBatch, device: Device = Depends(current_device), db: Session = Depends(get_db)):
    unique: dict[str, EventIn] = {}
    for e in batch.events:
        unique.setdefault(str(e.event_id), e)
    # ponytail: hai lô đồng thời trùng event_id có thể va IntegrityError; agent gửi tuần tự nên chấp nhận
    seen = set(db.scalars(select(Event.event_id).where(Event.event_id.in_(list(unique)))))
    fresh = [e for k, e in unique.items() if k not in seen]
    db.add_all(Event(event_id=str(e.event_id), ts=e.ts.astimezone(timezone.utc), device_id=device.id,
                     child_id=device.child_id, type=e.type, subject=e.subject, duration_sec=e.duration_sec,
                     policy_id=e.policy_id) for e in fresh)
    db.commit()
    return {"accepted": len(fresh), "duplicates": len(batch.events) - len(fresh)}
