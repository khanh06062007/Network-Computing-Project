"""Bản sao chính sách trên máy trẻ: chỉ nhận bản có chữ ký đúng, đúng trẻ, không cũ hơn bản đang giữ."""
import json
from datetime import datetime, timedelta

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from ogk.agent.store import LocalStore
from ogk.common.policy import Policy, default_policy_body, verify_policy


class PolicyCache:
    def __init__(self, store: LocalStore, pub: Ed25519PublicKey, child_id: int):
        self.store, self.pub, self.child_id = store, pub, child_id
        self.current = self._load()

    def _load(self) -> Policy | None:
        raw, sig = self.store.get("policy_json"), self.store.get("policy_sig")
        if raw is None or sig is None:
            return None
        data = json.loads(raw)
        if not verify_policy(data, sig, self.pub) or data.get("child_id") != self.child_id:
            return None  # kho cục bộ bị sửa: bỏ qua, chờ tải lại từ server
        return Policy.model_validate(data)

    @property
    def version(self) -> int:
        return self.current.version if self.current else 0

    def accept(self, policy_json: dict, signature: str, now: datetime) -> bool:
        if not verify_policy(policy_json, signature, self.pub):
            return False
        if policy_json.get("child_id") != self.child_id or policy_json.get("version", 0) < self.version:
            return False
        self.store.set("policy_json", json.dumps(policy_json, ensure_ascii=False))
        self.store.set("policy_sig", signature)
        self.current = Policy.model_validate(policy_json)
        self.mark_synced(now)
        return True

    def mark_synced(self, now: datetime) -> None:
        self.store.set("last_sync", now.isoformat())

    def effective(self, now: datetime) -> Policy:
        last = self.store.get("last_sync")
        if self.current and last:
            grace = timedelta(days=self.current.offline_grace_days)
            if now - datetime.fromisoformat(last) <= grace:
                return self.current
        # fail-closed: mất kết nối quá lâu (hoặc chưa có chính sách) → mặc định 6–11 tuổi
        return Policy(child_id=self.child_id, version=0, issued_at=now, **default_policy_body().model_dump())
