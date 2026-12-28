"""Sinh CA tự ký + chứng chỉ server cho lab:
`python scripts/gen_tls.py --out certs --host localhost --host 127.0.0.1 --host 192.168.1.10`

Ghi ca.pem/ca.key (10 năm) và server.pem/server.key (825 ngày, SAN cho mọi host, EKU serverAuth).
In SHA-256 của chứng chỉ server để agent ghim. Giữ ca.key ngoài máy server nếu được.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ogk.server.tlsgen import generate  # noqa: E402

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Sinh CA tự ký + chứng chỉ server TLS cho lab")
    p.add_argument("--out", default="certs")
    p.add_argument("--host", action="append", required=True, help="tên miền hoặc IP; lặp lại cho nhiều host")
    a = p.parse_args()
    fp = generate(Path(a.out), a.host)
    print(f"Đã ghi {a.out}/ca.pem, ca.key, server.pem, server.key")
    print(f"SHA-256 chứng chỉ server (ghim ở agent): {fp}")
