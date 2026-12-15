from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt

from aral.config import settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except ValueError:
        return False


def create_access_token(admin_id: int, token_version: int) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(admin_id),
        "tv": token_version,
        "iat": now,
        "exp": now + timedelta(hours=settings.jwt_ttl_hours),
    }
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")


def decode_access_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, settings.secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def new_api_key() -> tuple[str, str, str]:
    """Return (full_key, prefix, key_hash)."""
    prefix = secrets.token_hex(4)
    secret = secrets.token_urlsafe(24)
    full = f"aral_{prefix}_{secret}"
    return full, prefix, hashlib.sha256(full.encode()).hexdigest()


def hash_api_key(full_key: str) -> str:
    return hashlib.sha256(full_key.encode()).hexdigest()


def sign_node_request(secret: str, node_id: int, timestamp: int, body: bytes) -> str:
    body_hash = hashlib.sha256(body).hexdigest()
    message = f"{node_id}:{timestamp}:{body_hash}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify_node_signature(secret: str, node_id: int, timestamp: str, signature: str, body: bytes) -> bool:
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs(int(time.time()) - ts) > 300:
        return False
    expected = sign_node_request(secret, node_id, ts, body)
    return hmac.compare_digest(expected, signature or "")
