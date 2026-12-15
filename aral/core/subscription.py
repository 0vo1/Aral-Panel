from __future__ import annotations

import json
import urllib.parse
from typing import Any

from aral.config import settings
from aral.core.endpoints import build_endpoints, encode_links
from aral.core.links import render_clash, render_singbox, render_xray_subscription
from aral.db import Admin, Inbound, User, get_setting
from aral.core.status import effective_status


def select_format(explicit: str | None, user_agent: str) -> str:
    if explicit:
        value = explicit.strip().lower()
        if value in {"clash", "clash-meta", "mihomo"}:
            return "clash"
        if value in {"sing-box", "singbox", "sing_box"}:
            return "sing-box"
        if value in {"xray", "xray-json"}:
            return "xray"
        return "links"
    ua = (user_agent or "").lower()
    if "clash" in ua or "mihomo" in ua:
        return "clash"
    if "sing-box" in ua or "singbox" in ua:
        return "sing-box"
    return "links"


def content_type_for(fmt: str) -> str:
    return {
        "links": "text/plain; charset=utf-8",
        "clash": "text/yaml; charset=utf-8",
        "sing-box": "application/json; charset=utf-8",
        "xray": "application/json; charset=utf-8",
    }.get(fmt, "text/plain; charset=utf-8")


async def resolve_inbounds_for_user(session, user: User) -> list[Inbound]:
    from sqlalchemy import select

    group_ids = [g.id for g in user.groups if not g.is_disabled]
    if not group_ids:
        return []
    from aral.db import aral_group_inbounds

    stmt = (
        select(Inbound)
        .join(aral_group_inbounds, aral_group_inbounds.c.inbound_id == Inbound.id)
        .where(
            aral_group_inbounds.c.group_id.in_(group_ids),
            Inbound.is_disabled.is_(False),
        )
        .distinct()
    )
    result = await session.execute(stmt)
    return list(result.scalars().unique().all())


async def build_subscription(
    session, user: User, fmt: str = "links", request_base: str | None = None
) -> dict[str, Any]:
    server_address = await get_setting(session, "server_address", settings.default_server_address)
    inbounds = await resolve_inbounds_for_user(session, user)
    status = effective_status(user)
    usable = status == "active"
    endpoints = build_endpoints(user, inbounds, server_address) if usable else []

    if fmt == "clash":
        body = render_clash(endpoints)
    elif fmt == "sing-box":
        body = render_singbox(endpoints)
    elif fmt == "xray":
        body = render_xray_subscription(endpoints)
    else:
        body = encode_links(endpoints)

    admin: Admin | None = user.admin
    title = (admin.sub_title if admin and admin.sub_title else None) or str(
        await get_setting(session, "sub_title", settings.default_sub_title)
    )
    base = request_base or ""
    if admin and admin.sub_domain:
        base = admin.sub_domain.rstrip("/")
    support = (admin.support_url if admin and admin.support_url else None) or str(
        await get_setting(session, "support_url", settings.default_support_url) or ""
    )
    update_interval = int(await get_setting(session, "sub_update_interval_hours", settings.default_update_interval_hours))

    expire_ts = 0
    if user.expire_at is not None:
        expire_ts = int(user.expire_at.timestamp())
    total = user.data_limit or 0
    headers = {
        "Profile-Title": "base64:" + urllib.parse.quote(title),
        "Profile-Update-Interval": str(update_interval),
        "Subscription-Userinfo": (
            f"upload=0; download={user.used_traffic}; total={total}; expire={expire_ts}"
        ),
    }
    if support:
        headers["Support-Url"] = support
    if base:
        headers["Content-Disposition"] = f'attachment; filename="{user.username}.{fmt}"'
    return {
        "format": fmt,
        "body": body,
        "headers": headers,
        "status": status,
        "endpoints": len(endpoints),
        "username": user.username,
        "links": _plain_links(endpoints) if fmt == "links_plain" else None,
    }


def _plain_links(endpoints) -> list[str]:
    from aral.core.links import build_link

    return [link for link in (build_link(ep) for ep in endpoints) if link]


def subscription_json(user: User, sub_url: str) -> str:
    return json.dumps(
        {
            "username": user.username,
            "subscription_url": sub_url,
            "status": effective_status(user),
        },
        ensure_ascii=False,
    )
