"""Đồng bộ với server: heartbeat, tải chính sách đã ký, gửi lô sự kiện; tự refresh token, chịu mất mạng."""
from datetime import datetime

import json
import logging
import ssl
import time

import httpx

from ogk.agent import discovery
from ogk.agent.clock import TrustedClock
from ogk.agent.policy_cache import PolicyCache
from ogk.agent.store import LocalStore
from ogk.agent.tls import PinMismatch

BATCH = 500
FIND_EVERY_SEC = 30
log = logging.getLogger("ogk.agent")


class DeviceRevoked(Exception):
    """Server báo thiết bị đã bị phụ huynh gỡ (403 khi refresh)."""


class ServerClient:
    def __init__(self, http: httpx.Client, store: LocalStore, ssl_context: ssl.SSLContext | None = None):
        self.http, self.store, self.ssl_context = http, store, ssl_context  # ssl_context: WebSocket dùng chung

    def _save(self, d: dict) -> None:
        for k in ("device_id", "child_id", "access_token", "refresh_token"):
            if k in d:
                self.store.set(k, str(d[k]))

    def enroll(self, code: str, fingerprint: str) -> dict:
        d = self.http.post("/enroll", json={"code": code, "fingerprint": fingerprint}).raise_for_status().json()
        self._save(d)
        return d

    def _send(self, method: str, path: str, **kw) -> httpx.Response:
        return self.http.request(method, path, headers={"Authorization": f"Bearer {self.store.get('access_token')}"},
                                 **kw)

    def request(self, method: str, path: str, **kw) -> httpx.Response:
        r = self._send(method, path, **kw)
        if r.status_code != 401:
            return r
        r = self.http.post("/token/refresh", json={"device_id": int(self.store.get("device_id")),
                                                    "refresh_token": self.store.get("refresh_token")})
        if r.status_code == 403:
            raise DeviceRevoked()
        # 401 ở đây (token bị xoay mất): raise_for_status → HTTPError → Syncer coi như ngoại tuyến
        self._save(r.raise_for_status().json())
        return self._send(method, path, **kw)


class Syncer:
    def __init__(self, client: ServerClient, store: LocalStore, cache: PolicyCache, clock: TrustedClock,
                 mono=time.monotonic):
        self.client, self.store, self.cache, self.clock = client, store, cache, clock
        self.mono = mono
        self._pin_event_at = self._find_at = float("-inf")

    def _json(self, method: str, path: str, **kw) -> dict:
        return self.client.request(method, path, **kw).raise_for_status().json()

    def _find_server(self) -> bool:
        """Server đổi IP: tìm lại trong LAN (tối đa 1 lần/30 s). Thiết bị cũ không có tls_name: bỏ qua."""
        tls_name, pin, ctx = self.store.get("tls_name"), self.store.get("tls_pin"), self.client.ssl_context
        m = self.mono()
        if not (tls_name and pin and ctx) or m - self._find_at < FIND_EVERY_SEC:
            return False
        self._find_at = m
        urls = [str(self.client.http.base_url).rstrip("/"), *json.loads(self.store.get("server_urls") or "[]")]
        url = discovery.find_server(ctx, pin, tls_name, urls)
        if url is None:
            return False
        if url != urls[0]:
            log.info("Server đã chuyển sang %s", url)
            self.client.http.base_url = url  # một phép gán: luồng WebSocket/IPC thấy địa chỉ cũ hoặc mới, cả hai hợp lệ
            self.store.set("server_url", url)
        return True

    def _heartbeat(self, status: str, used_sec: int) -> dict:
        return self._json("POST", "/heartbeat", json={"policy_version": self.cache.version,
                                                      "quota_used_sec": used_sec, "status": status})

    def sync_once(self, status: str, used_sec: int) -> list[dict]:
        try:
            try:
                hb = self._heartbeat(status, used_sec)
            except (httpx.TransportError, PinMismatch):
                if not self._find_server():
                    raise
                hb = self._heartbeat(status, used_sec)
        except httpx.HTTPError:
            return []  # ngoại tuyến / server lỗi: thử lại ở nhịp sau
        except PinMismatch as exc:  # có thể bị chặn giữa đường: coi như ngoại tuyến, không áp gì
            m = time.monotonic()
            if m - self._pin_event_at >= 3600.0:
                self._pin_event_at = m
                log.error("Chứng chỉ server không khớp vân tay đã ghim: %s", exc)
                self.store.add_event("unlock_request", "tls_pin_mismatch", self.clock.now())
            return []
        self.clock.sync(datetime.fromisoformat(hb["server_time"]))
        now = self.clock.now()
        self.cache.mark_synced(now)
        try:
            if hb["policy_version"] != self.cache.version:
                p = self._json("GET", "/policy")
                self.cache.accept(p["policy"], p["signature"], now)
            while batch := self.store.pending_events(BATCH):
                self._json("POST", "/events", json={"events": batch})
                self.store.ack_events([e["event_id"] for e in batch])  # chỉ xóa sau 200
        except DeviceRevoked:
            raise
        except Exception:
            log.exception("Đồng bộ sau heartbeat lỗi")  # sự kiện còn trong hàng đợi; server khử trùng theo event_id nên gửi lại không đếm hai lần
        # lệnh đã được server đánh dấu giao ở heartbeat, nên luôn trả về dù bước sau lỗi
        return hb["commands"]
