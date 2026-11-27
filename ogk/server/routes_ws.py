import asyncio

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select, update

from ogk.server import clock
from ogk.server.models import Command, Device

router = APIRouter(tags=["ws"])


def _extract_token(websocket: WebSocket) -> str:
    auth = websocket.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return websocket.query_params.get("token", "")


def _authenticate_device(websocket: WebSocket) -> int | None:
    token = _extract_token(websocket)
    if not token:
        return None
    try:
        claims = jwt.decode(
            token,
            websocket.app.state.settings.jwt_secret,
            algorithms=["HS256"],
            options={"verify_exp": False, "require": ["exp", "sub"]},
        )
    except jwt.PyJWTError:
        return None
    if claims.get("role") != "device" or claims["exp"] <= clock.now().timestamp():
        return None
    device_id = int(claims["sub"])
    with websocket.app.state.sessionmaker() as db:
        device = db.get(Device, device_id)
        if device is None or device.revoked_at is not None:
            return None
        device.last_seen = clock.now()
        db.commit()
    return device_id


@router.websocket("/ws/device")
async def device_ws(websocket: WebSocket):
    device_id = _authenticate_device(websocket)
    if device_id is None:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    try:
        while True:
            with websocket.app.state.sessionmaker() as db:
                device = db.get(Device, device_id)
                if device is None or device.revoked_at is not None:
                    await websocket.close(code=1008)
                    return
                pending = list(db.scalars(
                    select(Command)
                    .where(Command.device_id == device_id, Command.delivered_at.is_(None))
                    .order_by(Command.id)
                ))
                for cmd in pending:
                    res = db.execute(
                        update(Command)
                        .where(Command.id == cmd.id, Command.delivered_at.is_(None))
                        .values(delivered_at=clock.now())
                    )
                    db.commit()
                    if res.rowcount == 1:
                        await websocket.send_json({"type": "command", "id": cmd.id, "kind": cmd.kind, "arg": cmd.arg})

            try:
                msg = await asyncio.wait_for(websocket.receive(), timeout=1.0)
                if msg.get("type") == "websocket.disconnect":
                    break
            except asyncio.TimeoutError:
                continue
            except (WebSocketDisconnect, RuntimeError):
                break
    except WebSocketDisconnect:
        pass
