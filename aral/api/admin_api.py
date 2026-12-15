from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.api.deps import get_current_admin, require_owner, require_staff
from aral.api.schemas import (
    AdminCreate,
    AdminUpdate,
    ApiKeyCreate,
    ChangePasswordRequest,
    LoginRequest,
    SettingsUpdate,
    SetupRequest,
)
from aral.api.serialize import admin_dict, iso, parse_dt
from aral.config import settings as app_settings
from aral.db import (
    Admin,
    ApiKey,
    AuditLog,
    Group,
    Inbound,
    Node,
    SessionLocal,
    User,
    get_session,
    get_setting,
    is_initialized,
    set_setting,
    utcnow,
)
from aral.core.subscription import resolve_inbounds_for_user
from aral.core.status import new_credentials
from aral.security import (
    create_access_token,
    hash_password,
    new_api_key,
    verify_password,
)

router = APIRouter(prefix="/api")

VALID_ROLES = {"owner", "admin", "reseller"}


async def audit(session: AsyncSession, admin_id: int | None, action: str, target: str | None = None) -> None:
    session.add(AuditLog(admin_id=admin_id, action=action, target=target))


async def ensure_defaults(session: AsyncSession) -> None:
    from aral.core.autoboot import detect_env_domain

    detected = detect_env_domain()
    defaults = {
        "server_address": detected or app_settings.default_server_address,
        "server_address_source": "auto",
        "sub_title": app_settings.default_sub_title,
        "support_url": app_settings.default_support_url,
        "sub_update_interval_hours": app_settings.default_update_interval_hours,
    }
    for key, value in defaults.items():
        if await get_setting(session, key) is None:
            await set_setting(session, key, value)


@router.get("/setup/status")
async def setup_status(session: AsyncSession = Depends(get_session)):
    initialized = await is_initialized(session)
    hint = ""
    if initialized:
        hint = str(await get_setting(session, "login_hint", "") or "")
    return {"initialized": initialized, "login_hint": hint}


@router.post("/setup")
async def setup(body: SetupRequest, session: AsyncSession = Depends(get_session)):
    if await is_initialized(session):
        raise HTTPException(status_code=409, detail="Already initialized")
    owner = Admin(
        username=body.username.strip(),
        password_hash=hash_password(body.password),
        role="owner",
    )
    session.add(owner)
    await session.commit()
    await ensure_defaults(session)
    await audit(session, owner.id, "setup")
    await session.commit()
    return {"ok": True, "access_token": create_access_token(owner.id, owner.token_version)}


@router.post("/auth/login")
async def login(body: LoginRequest, session: AsyncSession = Depends(get_session)):
    result = await session.execute(select(Admin).where(Admin.username == body.username.strip()))
    admin = result.scalar_one_or_none()
    if admin is None or not verify_password(body.password, admin.password_hash):
        raise HTTPException(status_code=401, detail="Wrong username or password")
    if admin.status != "active":
        raise HTTPException(status_code=403, detail="Admin is disabled")
    admin.last_login_at = utcnow()
    session.add(admin)
    await session.commit()
    return {"access_token": create_access_token(admin.id, admin.token_version), "admin": admin_dict(admin)}


@router.get("/auth/me")
async def me(admin: Admin = Depends(get_current_admin)):
    return admin_dict(admin)


@router.post("/auth/logout")
async def logout(admin: Admin = Depends(get_current_admin), session: AsyncSession = Depends(get_session)):
    admin.token_version += 1
    session.add(admin)
    await session.commit()
    return {"ok": True}


@router.post("/auth/password")
async def change_password(
    body: ChangePasswordRequest,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    if not verify_password(body.old_password, admin.password_hash):
        raise HTTPException(status_code=400, detail="Old password is wrong")
    admin.password_hash = hash_password(body.new_password)
    admin.token_version += 1
    session.add(admin)
    if admin.role == "owner":
        await set_setting(session, "login_hint", "")
    await session.commit()
    return {"ok": True, "access_token": create_access_token(admin.id, admin.token_version)}


# ---------------------------- admins ---------------------------------


@router.get("/admins")
async def list_admins(_: Admin = Depends(require_staff), session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Admin).order_by(Admin.id))).scalars().all()
    return [admin_dict(a) for a in rows]


@router.post("/admins")
async def create_admin(
    body: AdminCreate,
    actor: Admin = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
):
    if body.role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail="Invalid role")
    exists = (await session.execute(select(Admin).where(Admin.username == body.username.strip()))).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail="Username already exists")
    try:
        expires_at = parse_dt(body.expires_at)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    admin = Admin(
        username=body.username.strip(),
        password_hash=hash_password(body.password),
        role=body.role,
        status=body.status if body.status in {"active", "disabled"} else "active",
        data_limit=body.data_limit,
        expires_at=expires_at,
        sub_title=body.sub_title,
        sub_domain=body.sub_domain,
        support_url=body.support_url,
        custom_variables=body.custom_variables,
    )
    session.add(admin)
    await session.commit()
    await audit(session, actor.id, "admin.create", admin.username)
    await session.commit()
    return admin_dict(admin)


@router.patch("/admins/{admin_id}")
async def update_admin(
    admin_id: int,
    body: AdminUpdate,
    actor: Admin = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
):
    admin = await session.get(Admin, admin_id)
    if admin is None:
        raise HTTPException(status_code=404, detail="Admin not found")
    fields = body.model_fields_set
    if "password" in fields and body.password:
        admin.password_hash = hash_password(body.password)
        admin.token_version += 1
        if admin.role == "owner":
            await set_setting(session, "login_hint", "")
    if "role" in fields and body.role:
        if body.role not in VALID_ROLES:
            raise HTTPException(status_code=400, detail="Invalid role")
        admin.role = body.role
    if "status" in fields and body.status:
        if body.status not in {"active", "disabled"}:
            raise HTTPException(status_code=400, detail="Invalid status")
        admin.status = body.status
    if "data_limit" in fields:
        admin.data_limit = body.data_limit
    if "expires_at" in fields:
        try:
            admin.expires_at = parse_dt(body.expires_at)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    for name in ("sub_title", "sub_domain", "support_url", "custom_variables"):
        if name in fields:
            setattr(admin, name, getattr(body, name))
    session.add(admin)
    await session.commit()
    await audit(session, actor.id, "admin.update", admin.username)
    await session.commit()
    return admin_dict(admin)


@router.delete("/admins/{admin_id}")
async def delete_admin(
    admin_id: int,
    actor: Admin = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
):
    admin = await session.get(Admin, admin_id)
    if admin is None:
        raise HTTPException(status_code=404, detail="Admin not found")
    if admin.id == actor.id:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")
    if admin.role == "owner":
        owners = (await session.execute(select(func.count(Admin.id)).where(Admin.role == "owner"))).scalar_one()
        if owners <= 1:
            raise HTTPException(status_code=400, detail="Cannot delete the last owner")
    await session.delete(admin)
    await session.commit()
    await audit(session, actor.id, "admin.delete", admin.username)
    await session.commit()
    return {"ok": True}


# ---------------------------- api keys --------------------------------


@router.get("/api-keys")
async def list_api_keys(admin: Admin = Depends(get_current_admin), session: AsyncSession = Depends(get_session)):
    stmt = select(ApiKey).order_by(ApiKey.id.desc())
    if admin.role == "reseller":
        stmt = stmt.where(ApiKey.admin_id == admin.id)
    rows = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": k.id,
            "name": k.name,
            "prefix": k.prefix,
            "scopes": k.scopes,
            "enabled": k.enabled,
            "expires_at": iso(k.expires_at),
            "last_used_at": iso(k.last_used_at),
            "created_at": iso(k.created_at),
            "admin_id": k.admin_id,
        }
        for k in rows
    ]


@router.post("/api-keys")
async def create_api_key(
    body: ApiKeyCreate,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    try:
        expires_at = parse_dt(body.expires_at)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    full_key, prefix, key_hash = new_api_key()
    key = ApiKey(
        admin_id=admin.id,
        name=body.name,
        prefix=prefix,
        key_hash=key_hash,
        scopes=body.scopes,
        expires_at=expires_at,
    )
    session.add(key)
    await session.commit()
    await audit(session, admin.id, "api_key.create", body.name)
    await session.commit()
    return {"id": key.id, "api_key": full_key, "prefix": prefix}


@router.delete("/api-keys/{key_id}")
async def delete_api_key(
    key_id: int,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    key = await session.get(ApiKey, key_id)
    if key is None:
        raise HTTPException(status_code=404, detail="API key not found")
    if admin.role != "owner" and key.admin_id != admin.id:
        raise HTTPException(status_code=403, detail="Not allowed")
    await session.delete(key)
    await session.commit()
    return {"ok": True}


# ---------------------------- settings --------------------------------


@router.get("/settings")
async def read_settings(session: AsyncSession = Depends(get_session)):
    return {
        "server_address": await get_setting(session, "server_address", app_settings.default_server_address),
        "sub_title": await get_setting(session, "sub_title", app_settings.default_sub_title),
        "support_url": await get_setting(session, "support_url", app_settings.default_support_url),
        "sub_update_interval_hours": await get_setting(
            session, "sub_update_interval_hours", app_settings.default_update_interval_hours
        ),
    }


@router.patch("/settings")
async def write_settings(
    body: SettingsUpdate,
    actor: Admin = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
):
    for name in body.model_fields_set:
        value = getattr(body, name)
        if value is not None:
            await set_setting(session, name, value)
    if body.server_address is not None and body.server_address.strip():
        # the owner picked an address by hand; stop overwriting it with the learned domain
        await set_setting(session, "server_address_source", "manual")
    await audit(session, actor.id, "settings.update")
    await session.commit()
    return await read_settings(session)


# ---------------------------- stats -----------------------------------


@router.get("/system/stats")
async def system_stats(
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    user_stmt = select(User)
    if admin.role == "reseller":
        user_stmt = user_stmt.where(User.admin_id == admin.id)
    users = list((await session.execute(user_stmt)).scalars().unique().all())
    from aral.core.status import effective_status

    by_status: dict[str, int] = {}
    used_traffic = 0
    for user in users:
        status = effective_status(user)
        by_status[status] = by_status.get(status, 0) + 1
        used_traffic += user.used_traffic or 0

    nodes = (await session.execute(select(Node))).scalars().all()
    return {
        "users_total": len(users),
        "users_by_status": by_status,
        "used_traffic": used_traffic,
        "groups": (await session.execute(select(func.count(Group.id)))).scalar_one(),
        "inbounds": (await session.execute(select(func.count(Inbound.id)))).scalar_one(),
        "nodes_total": len(nodes),
        "nodes_connected": sum(1 for n in nodes if n.status == "connected"),
        "top_users": [
            {"username": u.username, "used_traffic": u.used_traffic, "data_limit": u.data_limit}
            for u in sorted(users, key=lambda x: x.used_traffic or 0, reverse=True)[:5]
        ],
    }
