from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.api.schemas import UsageReport
from aral.config import settings
from aral.core.subscription import build_subscription, content_type_for, select_format
from aral.core.status import effective_status
from aral.core.xray import collect_config_for_node, config_version, refresh_local_config
from aral.core.xray_process import xray_process
from aral.db import Admin, Node, NodeUsage, SessionLocal, User, as_utc, get_session, utcnow
from aral.security import verify_node_signature

logger = logging.getLogger("aral.public")

sub_router = APIRouter(prefix=settings.sub_path_prefix)
agent_router = APIRouter(prefix="/agent/v1")


async def _find_user_by_token(session: AsyncSession, token: str) -> User:
    result = await session.execute(select(User).where(User.sub_token == token))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    return user


@sub_router.get("/{token}/info")
async def subscription_info(token: str, session: AsyncSession = Depends(get_session)):
    user = await _find_user_by_token(session, token)
    from aral.api.serialize import user_dict

    data = user_dict(user)
    data.pop("credentials", None)
    return data


@sub_router.get("/{token}/{fmt}")
async def subscription_format(
    token: str,
    fmt: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    user = await _find_user_by_token(session, token)
    resolved = select_format(fmt, request.headers.get("user-agent", ""))
    result = await build_subscription(session, user, resolved, str(request.base_url).rstrip("/"))
    return Response(
        content=result["body"],
        media_type=content_type_for(resolved),
        headers=result["headers"],
    )


@sub_router.get("/{token}")
async def subscription_default(
    token: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    user = await _find_user_by_token(session, token)
    fmt = select_format(request.query_params.get("format"), request.headers.get("user-agent", ""))
    result = await build_subscription(session, user, fmt, str(request.base_url).rstrip("/"))
    return Response(
        content=result["body"],
        media_type=content_type_for(fmt),
        headers=result["headers"],
    )


# ---------------------------- node agent -------------------------------


async def _authenticate_node(
    request: Request,
    session: AsyncSession,
    x_node: str | None,
    x_timestamp: str | None,
    x_signature: str | None,
) -> tuple[Node, bytes]:
    if not x_node or not x_timestamp or not x_signature:
        raise HTTPException(status_code=401, detail="Missing node authentication headers")
    result = await session.execute(select(Node).where(Node.name == x_node))
    node = result.scalar_one_or_none()
    if node is None:
        raise HTTPException(status_code=401, detail="Unknown node")
    body = await request.body()
    if not verify_node_signature(node.secret, node.id, x_timestamp, x_signature, body):
        raise HTTPException(status_code=401, detail="Invalid node signature")
    return node, body


@agent_router.get("/config")
async def agent_config(
    request: Request,
    x_node: str | None = Header(default=None, alias="X-Aral-Node"),
    x_timestamp: str | None = Header(default=None, alias="X-Aral-Timestamp"),
    x_signature: str | None = Header(default=None, alias="X-Aral-Signature"),
    session: AsyncSession = Depends(get_session),
):
    node, _ = await _authenticate_node(request, session, x_node, x_timestamp, x_signature)
    node.last_seen_at = utcnow()
    if node.status == "connected":
        pass
    session.add(node)
    await session.commit()
    if node.status == "disabled":
        config = {"inbounds": [], "outbounds": [], "routing": {}}
    else:
        config = await collect_config_for_node(session, node.id)
    return {"version": config_version(config), "config": config}


@agent_router.post("/heartbeat")
async def agent_heartbeat(
    request: Request,
    x_node: str | None = Header(default=None, alias="X-Aral-Node"),
    x_timestamp: str | None = Header(default=None, alias="X-Aral-Timestamp"),
    x_signature: str | None = Header(default=None, alias="X-Aral-Signature"),
    session: AsyncSession = Depends(get_session),
):
    node, body = await _authenticate_node(request, session, x_node, x_timestamp, x_signature)
    import json

    payload: dict = {}
    if body:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = {}
    now = utcnow()
    node.last_seen_at = now
    if node.status != "disabled":
        node.status = "connected"
    node.version = str(payload.get("version") or node.version or "")[:32] or node.version
    node.message = str(payload.get("message") or "")[:500] or None
    session.add(node)
    await session.commit()
    return {"ok": True, "time": now.isoformat()}


@agent_router.post("/usage")
async def agent_usage(
    request: Request,
    x_node: str | None = Header(default=None, alias="X-Aral-Node"),
    x_timestamp: str | None = Header(default=None, alias="X-Aral-Timestamp"),
    x_signature: str | None = Header(default=None, alias="X-Aral-Signature"),
    session: AsyncSession = Depends(get_session),
):
    node, body = await _authenticate_node(request, session, x_node, x_timestamp, x_signature)
    import json

    try:
        report = UsageReport.model_validate(json.loads(body or b"{}"))
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Invalid usage payload") from None

    now = utcnow()
    node.last_seen_at = now
    if node.status != "disabled":
        node.status = "connected"
    session.add(node)

    status_changed = False
    total_up = 0
    total_down = 0
    for username, entry in report.users.items():
        up, down = max(0, int(entry.up)), max(0, int(entry.down))
        total_up += up
        total_down += down
        result = await session.execute(select(User).where(User.username == username))
        user = result.scalar_one_or_none()
        if user is None:
            continue
        used = up + down
        if used == 0:
            continue
        # on-hold timer starts on first traffic
        if user.status == "on_hold" and user.on_hold_started_at is None and user.on_hold_expire_duration:
            from datetime import timedelta

            user.on_hold_started_at = now
            user.expire_at = now + timedelta(seconds=user.on_hold_expire_duration)
            user.status = "active"
            user.last_status_change = now
            status_changed = True
        user.used_traffic = (user.used_traffic or 0) + used
        if user.admin_id is not None:
            admin = await session.get(Admin, user.admin_id)
            if admin is not None:
                admin.used_traffic = (admin.used_traffic or 0) + used
                session.add(admin)
        computed = effective_status(user, now)
        if user.status != "disabled" and computed != user.status:
            user.status = computed
            user.last_status_change = now
            status_changed = True
        session.add(user)

        usage_row = (
            await session.execute(
                select(NodeUsage).where(NodeUsage.node_id == node.id, NodeUsage.user_id == user.id)
            )
        ).scalar_one_or_none()
        if usage_row is None:
            session.add(NodeUsage(node_id=node.id, user_id=user.id, used_traffic=used))
        else:
            usage_row.used_traffic = (usage_row.used_traffic or 0) + used
            session.add(usage_row)

    for username in report.online:
        result = await session.execute(select(User).where(User.username == username))
        user = result.scalar_one_or_none()
        if user is not None:
            user.online_at = now
            session.add(user)

    node.usage_up = (node.usage_up or 0) + total_up
    node.usage_down = (node.usage_down or 0) + total_down
    session.add(node)
    await session.commit()

    if status_changed:
        changed = await refresh_local_config(session)
        if changed and xray_process.enabled:
            xray_process.restart()
    return {"ok": True, "applied_users": len(report.users)}


__all__ = ["SessionLocal", "agent_router", "as_utc", "sub_router"]
