from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.api.admin_api import audit
from aral.api.deps import ensure_can_manage, get_current_admin
from aral.api.schemas import UserCreate, UserUpdate
from aral.api.serialize import parse_dt, user_dict
from aral.core.status import effective_status, new_credentials
from aral.core.xray import refresh_local_config
from aral.core.xray_process import xray_process
from aral.db import Admin, Group, UsageLog, User, get_session, utcnow

router = APIRouter(prefix="/api/users")

RESET_STRATEGIES = {"no_reset", "daily", "weekly", "monthly"}
EXPLICIT_STATUSES = {"active", "disabled", "on_hold"}


async def _apply_core_change(session: AsyncSession) -> None:
    changed = await refresh_local_config(session)
    if changed and xray_process.enabled:
        xray_process.restart()


def _scope(stmt, admin: Admin):
    if admin.role == "reseller":
        return stmt.where(User.admin_id == admin.id)
    return stmt


async def _check_reseller_quota(session: AsyncSession, admin: Admin, extra_limit: int, exclude_user_id: int | None = None) -> None:
    if admin.role != "reseller":
        return
    if admin.data_limit is None:
        return
    stmt = select(func.coalesce(func.sum(User.data_limit), 0)).where(User.admin_id == admin.id)
    if exclude_user_id is not None:
        stmt = stmt.where(User.id != exclude_user_id)
    allocated = (await session.execute(stmt)).scalar_one()
    if allocated + extra_limit > admin.data_limit:
        raise HTTPException(status_code=400, detail="Reseller data quota exceeded")


@router.get("")
async def list_users(
    q: str | None = None,
    status: str | None = None,
    group_id: int | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    stmt = _scope(select(User), admin)
    if q:
        stmt = stmt.where(User.username.ilike(f"%{q.strip()}%"))
    rows = (await session.execute(stmt.order_by(User.id.desc()))).scalars().unique().all()
    if group_id is not None:
        rows = [u for u in rows if any(g.id == group_id for g in u.groups)]
    if status:
        rows = [u for u in rows if effective_status(u) == status]
    total = len(rows)
    rows = rows[offset : offset + limit]
    return {"total": total, "items": [user_dict(u) for u in rows]}


@router.post("")
async def create_user(
    body: UserCreate,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    username = body.username.strip()
    if not username or any(ch.isspace() for ch in username):
        raise HTTPException(status_code=400, detail="Username must not contain spaces")
    exists = (await session.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail="Username already exists")
    if body.reset_strategy not in RESET_STRATEGIES:
        raise HTTPException(status_code=400, detail="Invalid reset strategy")
    try:
        expire_at = parse_dt(body.expire_at)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    await _check_reseller_quota(session, admin, body.data_limit or 0)

    creds = new_credentials()
    if body.credentials:
        creds.update({k: v for k, v in body.credentials.items() if k in creds and v})
    status = body.status if body.status in {"active", "disabled", "on_hold"} else "active"
    if body.on_hold_expire_duration and status == "active" and expire_at is None:
        status = "on_hold"

    user = User(
        username=username,
        credentials=creds,
        status=status,
        data_limit=body.data_limit,
        expire_at=expire_at,
        reset_strategy=body.reset_strategy,
        on_hold_expire_duration=body.on_hold_expire_duration,
        auto_delete_in_days=body.auto_delete_in_days,
        hwid_limit=body.hwid_limit,
        note=body.note,
        admin_id=admin.id,
    )
    if body.group_ids:
        groups = (await session.execute(select(Group).where(Group.id.in_(body.group_ids)))).scalars().unique().all()
        if len(groups) != len(set(body.group_ids)):
            raise HTTPException(status_code=400, detail="Unknown group id")
        user.groups = list(groups)
    else:
        # No group picked: attach the default group so the user has working configs right away.
        default_group = (await session.execute(select(Group).order_by(Group.id).limit(1))).scalar_one_or_none()
        if default_group is not None:
            user.groups = [default_group]
    session.add(user)
    await session.commit()
    await session.refresh(user)
    await audit(session, admin.id, "user.create", user.username)
    await session.commit()
    await _apply_core_change(session)
    return user_dict(user)


async def _get_scoped_user(session: AsyncSession, admin: Admin, user_id: int) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    ensure_can_manage(admin, user.admin_id)
    return user


@router.get("/{user_id}")
async def get_user(
    user_id: int,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    return user_dict(await _get_scoped_user(session, admin, user_id))


@router.patch("/{user_id}")
async def update_user(
    user_id: int,
    body: UserUpdate,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    user = await _get_scoped_user(session, admin, user_id)
    fields = body.model_fields_set
    if "reset_strategy" in fields and body.reset_strategy:
        if body.reset_strategy not in RESET_STRATEGIES:
            raise HTTPException(status_code=400, detail="Invalid reset strategy")
        user.reset_strategy = body.reset_strategy
    if "data_limit" in fields:
        await _check_reseller_quota(session, admin, body.data_limit or 0, exclude_user_id=user.id)
        user.data_limit = body.data_limit
    if "expire_at" in fields:
        try:
            user.expire_at = parse_dt(body.expire_at)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    for name in ("on_hold_expire_duration", "auto_delete_in_days", "hwid_limit", "note"):
        if name in fields:
            setattr(user, name, getattr(body, name))
    if "credentials" in fields and body.credentials:
        creds = dict(user.credentials or {})
        creds.update({k: v for k, v in body.credentials.items() if k in new_credentials() and v})
        user.credentials = creds
    if "group_ids" in fields and body.group_ids is not None:
        groups = (await session.execute(select(Group).where(Group.id.in_(body.group_ids)))).scalars().unique().all()
        if len(groups) != len(set(body.group_ids)):
            raise HTTPException(status_code=400, detail="Unknown group id")
        user.groups = list(groups)
    if "status" in fields and body.status:
        if body.status not in EXPLICIT_STATUSES:
            raise HTTPException(status_code=400, detail="Allowed statuses: active, disabled, on_hold")
        user.status = body.status
        user.last_status_change = utcnow()
        if body.status == "on_hold" and user.on_hold_started_at is None:
            user.on_hold_started_at = None
    if user.status not in {"disabled", "on_hold"}:
        computed = effective_status(user)
        # explicit "active" clears an expired/limited mark only when the cause is gone
        user.status = computed
        user.last_status_change = utcnow()
    session.add(user)
    await session.commit()
    await audit(session, admin.id, "user.update", user.username)
    await session.commit()
    await _apply_core_change(session)
    return user_dict(user)


@router.delete("/{user_id}")
async def delete_user(
    user_id: int,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    user = await _get_scoped_user(session, admin, user_id)
    username = user.username
    await session.delete(user)
    await session.commit()
    await audit(session, admin.id, "user.delete", username)
    await session.commit()
    await _apply_core_change(session)
    return {"ok": True}


@router.post("/{user_id}/reset-traffic")
async def reset_user_traffic(
    user_id: int,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    user = await _get_scoped_user(session, admin, user_id)
    now = utcnow()
    session.add(UsageLog(user_id=user.id, used_traffic_at_reset=user.used_traffic, reset_at=now))
    user.used_traffic = 0
    user.last_reset_at = now
    if user.status == "limited":
        user.status = "active"
        user.last_status_change = now
    session.add(user)
    await session.commit()
    await audit(session, admin.id, "user.reset_traffic", user.username)
    await session.commit()
    await _apply_core_change(session)
    return user_dict(user)


@router.post("/{user_id}/revoke-sub")
async def revoke_sub(
    user_id: int,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    import secrets

    user = await _get_scoped_user(session, admin, user_id)
    user.sub_token = secrets.token_urlsafe(24)
    user.sub_updated_at = utcnow()
    session.add(user)
    await session.commit()
    await audit(session, admin.id, "user.revoke_sub", user.username)
    await session.commit()
    return user_dict(user)
