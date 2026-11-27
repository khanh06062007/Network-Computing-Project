"""Chuẩn bị nhanh cho thử nghiệm/demo: phụ huynh + trẻ + quota 3 phút + mã ghép.

    .venv\\Scripts\\python scripts\\demo_setup.py --server http://localhost:8000
"""
import argparse
import sys

import httpx

from ogk.common.policy import default_policy_body

sys.stdout.reconfigure(encoding="utf-8")
ap = argparse.ArgumentParser()
ap.add_argument("--server", default="http://localhost:8000")
ap.add_argument("--email", default="phuhuynh@example.com")
ap.add_argument("--password", default="matkhau-demo-123")
ap.add_argument("--quota", type=int, default=3, help="phút/ngày (cả ngày thường và cuối tuần)")
a = ap.parse_args()

c = httpx.Client(base_url=a.server, timeout=10)
c.post("/auth/register", json={"email": a.email, "password": a.password})  # 409 nếu đã có: bỏ qua
r = c.post("/auth/login", json={"email": a.email, "password": a.password})
r.raise_for_status()
h = {"X-CSRF-Token": r.json()["csrf_token"]}

child = c.post("/children", json={"name": "Bé An", "birth_year": 2017}, headers=h).raise_for_status().json()
body = {**default_policy_body().model_dump(), "weekday_quota_min": a.quota, "weekend_quota_min": a.quota,
        "schedule": ["1" * 48] * 7}
c.put(f"/children/{child['id']}/policy", json=body, headers=h).raise_for_status()
code = c.post(f"/children/{child['id']}/enroll-codes", headers=h).raise_for_status().json()["code"]

print(f"Phụ huynh: {a.email} / {a.password}")
print(f"Trẻ: {child['name']} (id {child['id']}), quota {a.quota} phút/ngày, lịch cho phép cả ngày")
print(f"Mã ghép (hạn 10 phút): {code}")
print("\nGhép đôi agent:")
print(f"  .venv\\Scripts\\python -m ogk.agent enroll --server {a.server} --code {code}"
      " --pubkey certs\\policy_signing.pub.pem")
