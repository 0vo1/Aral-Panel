from __future__ import annotations

from datetime import datetime

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.db import Admin, ApiKey, get_session, utcnow
from aral.security import decode_access_token, hash_api_key


async def get_current_admin(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    session: AsyncSession = Depends(get_session),
) -> Admin:
    raw_token: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization[7:].strip()
    elif x_api_key:
        raw_token = x_api_key.strip()
    if not raw_token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    admin: Admin | None = None
    scopes: list[str] = []
    if raw_token.startswith("aral_"):
        parts = raw_token.split("_")
        if len(parts) != 3:
            raise HTTPException(status_code=401, detail="Invalid API key")
        prefix = parts[1]
        result = await session.execute(select(ApiKey).where(ApiKey.prefix == prefix))
        key = result.scalar_one_or_none()
        if key is None or not key.enabled or key.key_hash != hash_api_key(raw_token):
            raise HTTPException(status_code=401, detail="Invalid API key")
        expires = key.expires_at
        if expires is not None and expires.replace(tzinfo=expires.tzinfo) <= utcnow():
            raise HTTPException(status_code=401, detail="API key expired")
        key.last_used_at = utcnow()
        session.add(key)
        await session.commit()
        admin = await session.get(Admin, key.admin_id)
        scopes = list(key.scopes or [])
    else:
        payload = decode_access_token(raw_token)
        if not payload:
            raise HTTPException(status_code=401, detail="Invalid token")
        try:
            admin_id = int(payload.get("sub", "0"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=401, detail="Invalid token") from None
        admin = await session.get(Admin, admin_id)
        if admin is None or payload.get("tv") != admin.token_version:
            raise HTTPException(status_code=401, detail="Token revoked")

    if admin is None:
        raise HTTPException(status_code=401, detail="Admin not found")
    if admin.status != "active":
        raise HTTPException(status_code=403, detail="Admin is disabled")
    if admin.role == "reseller":
        expires = admin.expires_at
        if expires is not None and expires <= utcnow():
            raise HTTPException(status_code=403, detail="Reseller account expired")
    if scopes and "*" not in scopes:
        method = request.method.upper()
        needed = "write" if method in {"POST", "PUT", "PATCH", "DELETE"} else "read"
        if needed not in scopes and request.url.path != "/api/auth/me":
            raise HTTPException(status_code=403, detail="API key scope denied")
    request.state.admin = admin
    return admin


def require_owner(admin: Admin = Depends(get_current_admin)) -> Admin:
    if admin.role != "owner":
        raise HTTPException(status_code=403, detail="Owner role required")
    return admin


def require_staff(admin: Admin = Depends(get_current_admin)) -> Admin:
    if admin.role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Staff role required")
    return admin


def ensure_can_manage(admin: Admin, target_admin_id: int | None) -> None:
    if admin.role == "reseller" and target_admin_id != admin.id:
        raise HTTPException(status_code=403, detail="Not allowed to manage this user")


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None
