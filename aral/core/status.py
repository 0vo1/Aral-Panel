from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from aral.db import Admin, User, as_utc, utcnow

TERMINAL_STATUSES = {"limited", "expired"}


def new_credentials() -> dict[str, str]:
    return {
        "uuid": str(uuid.uuid4()),
        "password": secrets.token_urlsafe(18),
        "ss_password": secrets.token_urlsafe(18),
    }


def effective_status(user: User, now: datetime | None = None) -> str:
    """Compute the live status from expiry, quota and on-hold state."""
    now = now or utcnow()
    if user.status == "disabled":
        return "disabled"
    if user.status == "on_hold":
        if user.on_hold_expire_duration and user.on_hold_started_at:
            started = as_utc(user.on_hold_started_at)
            if started and started + timedelta(seconds=user.on_hold_expire_duration) <= now:
                return "expired"
        return "on_hold"
    expire_at = as_utc(user.expire_at)
    if expire_at is not None and expire_at <= now:
        return "expired"
    if user.data_limit is not None and user.used_traffic >= user.data_limit:
        return "limited"
    return "active"


def apply_status_transition(user: User, new_status: str, now: datetime | None = None) -> bool:
    if user.status == new_status:
        return False
    # A disabled user is never reactivated by the scheduler.
    if user.status == "disabled" and new_status != "disabled" and user.status != "on_hold":
        return False
    user.status = new_status
    user.last_status_change = now or utcnow()
    return True


def admin_quota_exceeded(admin: Admin, extra_bytes: int = 0) -> bool:
    if admin.role != "reseller":
        return False
    if admin.data_limit is not None and admin.used_traffic + extra_bytes > admin.data_limit:
        return True
    expires = as_utc(admin.expires_at)
    return expires is not None and expires <= utcnow()


def next_reset_time(last_reset_at: datetime, strategy: str) -> datetime | None:
    base = as_utc(last_reset_at) or utcnow()
    if strategy == "daily":
        return base + timedelta(days=1)
    if strategy == "weekly":
        return base + timedelta(days=7)
    if strategy == "monthly":
        return base + timedelta(days=30)
    return None
