"""Sinh khóa ký chính sách Ed25519: `python scripts/gen_signing_key.py certs/policy_signing.pem`.

Ghi khóa bí mật (giữ trên server) và `<out>.pub.pem` (cài kèm agent).
"""
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.stdout.reconfigure(encoding="utf-8")
out = Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
key = Ed25519PrivateKey.generate()
out.write_bytes(
    key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
)
out.with_suffix(".pub.pem").write_bytes(
    key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
)
print(f"Đã ghi {out} và {out.with_suffix('.pub.pem')}")
