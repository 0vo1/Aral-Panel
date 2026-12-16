from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.api.admin_api import audit
from aral.api.deps import get_current_admin, require_staff
from aral.api.schemas import ScannerApply, ScannerStart
from aral.config import settings
from aral.core.scanner import (
    DEFAULT_CIDR,
    DEFAULT_CONCURRENCY,
    apply_clean_hosts,
    clean_hosts_summary,
    clear_clean_hosts,
    scanner,
)
from aral.db import Admin, User, get_session, get_setting

router = APIRouter(prefix="/api/scanner")


async def _scanner_extras(session: AsyncSession) -> dict:
    """Ready-made WS links for the scan box plus the clean-IP host summary."""
    from aral.core.endpoints import build_endpoints
    from aral.core.links import build_link
    from aral.core.status import effective_status
    from aral.core.subscription import resolve_inbounds_for_user

    server_address = await get_setting(session, "server_address", settings.default_server_address)
    users = list(
        (await session.execute(select(User).order_by(User.id))).scalars().unique().all()
    )
    configs: list[dict[str, str]] = []
    for user in users:
        if effective_status(user) != "active":
            continue
        inbounds = await resolve_inbounds_for_user(session, user)
        for endpoint in build_endpoints(user, inbounds, server_address):
            if endpoint.protocol != "vless" or endpoint.network != "ws":
                continue
            if "|" in (endpoint.remark or ""):
                continue  # base configs only, location copies share the same path
            link = build_link(endpoint)
            if link:
                configs.append({"label": endpoint.remark, "link": link, "user": user.username})
        break
    clean = await clean_hosts_summary(session)
    return {
        "configs": configs[:10],
        "defaults": {"cidr": DEFAULT_CIDR, "concurrency": DEFAULT_CONCURRENCY},
        "clean_hosts": clean["count"],
        "clean_ips": clean["ips"],
    }


@router.get("")
async def scanner_state(
    _: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    return {**scanner.snapshot(), **(await _scanner_extras(session))}


@router.post("/start")
async def scanner_start(
    body: ScannerStart,
    _: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    try:
        snapshot = await scanner.start(body.link, body.cidr, body.concurrency)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {**snapshot, **(await _scanner_extras(session))}


@router.post("/cancel")
async def scanner_cancel(
    _: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    result = scanner.cancel()
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=str(result.get("error") or "cancel failed"))
    return {**scanner.snapshot(), "ok": True, **(await _scanner_extras(session))}


@router.post("/apply")
async def scanner_apply(
    body: ScannerApply,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await apply_clean_hosts(session, body.link, body.ips)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    await session.commit()
    await audit(session, actor.id, "scanner.apply", result["inbound_tag"])
    await session.commit()
    clean = await clean_hosts_summary(session)
    return {
        "ok": True,
        **result,
        "clean_hosts": clean["count"],
        "clean_ips": clean["ips"],
    }


@router.delete("/clean")
async def scanner_clear(
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    removed = await clear_clean_hosts(session)
    await session.commit()
    await audit(session, actor.id, "scanner.clear", str(removed))
    await session.commit()
    return {"ok": True, "removed": removed, "clean_hosts": 0, "clean_ips": []}
