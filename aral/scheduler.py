from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import select

from aral.config import settings
from aral.core.status import apply_status_transition, effective_status, next_reset_time
from aral.core.xray import refresh_local_config
from aral.core.xray_process import xray_process
from aral.db import Node, SessionLocal, UsageLog, User, as_utc, utcnow

logger = logging.getLogger("aral.scheduler")

NODE_TIMEOUT_SECONDS = 90
ONLINE_TIMEOUT_SECONDS = 180


async def run_cycle(session) -> None:
    now = utcnow()
    users = list((await session.execute(select(User))).scalars().unique().all())

    for user in users:
        changed = False

        # On-hold expiry starts once traffic is seen (handled in usage application).
        if user.status == "on_hold" and user.on_hold_expire_duration and user.on_hold_started_at:
            started = as_utc(user.on_hold_started_at)
            if started and started + timedelta(seconds=user.on_hold_expire_duration) <= now:
                user.status = "expired"
                user.last_status_change = now
                changed = True

        # Data reset strategies.
        due = next_reset_time(user.last_reset_at, user.reset_strategy)
        if due is not None and due <= now:
            session.add(UsageLog(user_id=user.id, used_traffic_at_reset=user.used_traffic, reset_at=now))
            user.used_traffic = 0
            user.last_reset_at = now
            changed = True

        if user.status != "disabled":
            computed = effective_status(user, now)
            if computed != user.status:
                if apply_status_transition(user, computed, now):
                    changed = True

        if user.status in {"expired", "limited"} and user.auto_delete_in_days:
            since = as_utc(user.last_status_change) or as_utc(user.created_at)
            if since and since + timedelta(days=user.auto_delete_in_days) <= now:
                await session.delete(user)
                continue

        if user.online_at is not None:
            online = as_utc(user.online_at)
            if online and online + timedelta(seconds=ONLINE_TIMEOUT_SECONDS) <= now:
                user.online_at = None
                changed = True

        if changed:
            session.add(user)

    nodes = list((await session.execute(select(Node))).scalars().all())
    for node in nodes:
        if node.status == "connected":
            seen = as_utc(node.last_seen_at)
            if seen is None or seen + timedelta(seconds=NODE_TIMEOUT_SECONDS) <= now:
                node.status = "connecting"
                session.add(node)

    await session.commit()

    changed = await refresh_local_config(session)
    if changed:
        if xray_process.enabled:
            xray_process.restart()
        else:
            xray_process.ensure()


async def scheduler_loop() -> None:
    while True:
        try:
            async with SessionLocal() as session:
                await run_cycle(session)
        except Exception:  # noqa: BLE001
            logger.exception("scheduler cycle failed")
        await asyncio.sleep(settings.scheduler_interval)


async def enforce_now() -> None:
    """Run one enforcement cycle immediately (used after mutations)."""
    try:
        async with SessionLocal() as session:
            await run_cycle(session)
    except Exception:  # noqa: BLE001
        logger.exception("enforce_now failed")
