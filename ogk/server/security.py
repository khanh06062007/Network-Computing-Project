import hashlib
import secrets

from passlib.context import CryptContext

_ctx = CryptContext(schemes=["argon2"], argon2__type="ID")


def hash_password(pw: str) -> str:
    return _ctx.hash(pw)


def verify_password(pw: str, hashed: str) -> bool:
    return _ctx.verify(pw, hashed)


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()
