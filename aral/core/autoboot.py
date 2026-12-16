"""Zero-touch bootstrap: make a fresh deploy ready without manual steps.

On the first boot the panel creates:
  - an owner account (admin / admin by default, or env ARAL_OWNER_USERNAME / ARAL_OWNER_PASSWORD)
  - a default group with ready-made configs (VLESS / VMess / Trojan over WS,
    HTTPUpgrade and XHTTP), each with its own local port and secret path
  - an edge host for every config on port 443 (TLS), plus the location sets
  - one demo user so a subscription link works immediately

The public domain is taken from the platform env vars when present, and is
otherwise learned from the Host header of the first real visit.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import uuid

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.config import settings
from aral.core.status import new_credentials
from aral.db import (
    Admin,
    Group,
    Host,
    Inbound,
    User,
    aral_group_inbounds,
    get_setting,
    set_setting,
)
from aral.security import hash_password

logger = logging.getLogger("aral.autoboot")

AUTO_ADDRESS = "@auto"

_DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_SKIP_HOSTS = {
    "healthcheck.railway.app",
    "localhost",
    "127.0.0.1",
}

# Ready-made default configs.  All of them sit behind the public TLS edge on 443;
# the local ports are only used between nginx and the Xray core.
DEFAULT_INBOUNDS: tuple[dict[str, str | int], ...] = (
    {
        "tag": "aral-vless-ws",
        "protocol": "vless",
        "port": 10001,
        "network": "ws",
        "prefix": "/ws/",
        "remark": "⚡ ARAL VLESS WS",
        "fingerprint": "chrome",
    },
    {
        "tag": "aral-vless-ws-2",
        "protocol": "vless",
        "port": 10002,
        "network": "ws",
        "prefix": "/stream/",
        "remark": "🚀 ARAL VLESS WS 2",
        "fingerprint": "firefox",
    },
    {
        "tag": "aral-trojan-ws",
        "protocol": "trojan",
        "port": 10003,
        "network": "ws",
        "prefix": "/live/",
        "remark": "🔥 ARAL Trojan WS",
        "fingerprint": "safari",
    },
    {
        "tag": "aral-vmess-ws",
        "protocol": "vmess",
        "port": 10004,
        "network": "ws",
        "prefix": "/gw/",
        "remark": "💎 ARAL VMess WS",
        "fingerprint": "edge",
    },
    {
        "tag": "aral-vless-hu",
        "protocol": "vless",
        "port": 10005,
        "network": "httpupgrade",
        "prefix": "/cdn/",
        "remark": "🌙 ARAL VLESS HTTPUpgrade",
        "fingerprint": "ios",
    },
    {
        "tag": "aral-vless-xhttp",
        "protocol": "vless",
        "port": 10006,
        "network": "xhttp",
        "prefix": "/xh/",
        "remark": "⚡ ARAL VLESS XHTTP",
        "fingerprint": "chrome",
    },
    {
        "tag": "aral-vmess-hu",
        "protocol": "vmess",
        "port": 10007,
        "network": "httpupgrade",
        "prefix": "/vh/",
        "remark": "💎 ARAL VMess HTTPUpgrade",
        "fingerprint": "firefox",
    },
    {
        "tag": "aral-vmess-xhttp",
        "protocol": "vmess",
        "port": 10008,
        "network": "xhttp",
        "prefix": "/vx/",
        "remark": "💎 ARAL VMess XHTTP",
        "fingerprint": "edge",
    },
    {
        "tag": "aral-trojan-hu",
        "protocol": "trojan",
        "port": 10009,
        "network": "httpupgrade",
        "prefix": "/th/",
        "remark": "🔥 ARAL Trojan HTTPUpgrade",
        "fingerprint": "safari",
    },
    {
        "tag": "aral-trojan-xhttp",
        "protocol": "trojan",
        "port": 10010,
        "network": "xhttp",
        "prefix": "/tx/",
        "remark": "🔥 ARAL Trojan XHTTP",
        "fingerprint": "ios",
    },
    {
        "tag": "aral-vless-ws-3",
        "protocol": "vless",
        "port": 10011,
        "network": "ws",
        "prefix": "/edge/",
        "remark": "🌊 ARAL VLESS WS 3",
        "fingerprint": "chrome",
    },
    {
        "tag": "aral-vless-hu-2",
        "protocol": "vless",
        "port": 10012,
        "network": "httpupgrade",
        "prefix": "/static/",
        "remark": "🌙 ARAL VLESS HTTPUpgrade 2",
        "fingerprint": "firefox",
    },
)


def valid_public_host(raw: str | None) -> str:
    """Return a normalized public hostname, or an empty string when it is not usable."""
    value = (raw or "").strip().lower()
    if not value:
        return ""
    if "://" in value:
        # Origin / Referer style values
        from urllib.parse import urlsplit

        value = (urlsplit(value).hostname or "").lower()
        if not value:
            return ""
    # strip port (supports bare IPv6 in brackets and host:port)
    if value.startswith("["):
        value = value.split("]", 1)[0].lstrip("[")
    elif value.count(":") == 1:
        value = value.split(":", 1)[0]
    value = value.rstrip(".")
    if not _DOMAIN_RE.match(value):
        return ""
    if value in _SKIP_HOSTS or value.endswith(".railway.internal") or value.endswith(".local"):
        return ""
    return value


def detect_env_domain() -> str:
    """Find the public domain from platform variables, if the platform gives us one."""
    for name in (
        "PUBLIC_DOMAIN",
        "RAILWAY_PUBLIC_DOMAIN",
        "RENDER_EXTERNAL_HOSTNAME",
        "KOYEB_PUBLIC_DOMAIN",
        "FLY_PUBLIC_DOMAIN",
    ):
        host = valid_public_host(os.getenv(name))
        if host:
            return host
    fly_app = (os.getenv("FLY_APP_NAME") or "").strip()
    if fly_app:
        host = valid_public_host(f"{fly_app}.fly.dev")
        if host:
            return host
    configured = valid_public_host(os.getenv("ARAL_SERVER_ADDRESS"))
    return configured


async def learn_domain(session: AsyncSession, raw_host: str | None) -> bool:
    """Update the stored server address from a real request Host header."""
    host = valid_public_host(raw_host)
    if not host:
        return False
    source = await get_setting(session, "server_address_source", "auto")
    if source == "manual":
        return False
    current = str(await get_setting(session, "server_address", "") or "")
    if current == host:
        return False
    await set_setting(session, "server_address", host)
    logger.info("public domain learned from request: %s", host)
    return True


def _inbound_path(inbound: Inbound) -> str:
    stream = inbound.stream_settings or {}
    network = str(stream.get("network") or inbound.network or "").lower()
    if network == "ws":
        return str((stream.get("wsSettings") or {}).get("path") or "/")
    if network == "httpupgrade":
        return str((stream.get("httpupgradeSettings") or {}).get("path") or "/")
    if network == "xhttp":
        return str((stream.get("xhttpSettings") or {}).get("path") or "/")
    return str((stream.get("wsSettings") or {}).get("path") or "/")


def _build_default_inbound(spec: dict[str, str | int], port: int) -> Inbound:
    network = str(spec["network"])
    path = f"{spec['prefix']}{uuid.uuid4()}"
    stream: dict = {
        "network": network,
        "security": "none",
        "sockopt": {"tcpNoDelay": True},
    }
    if network == "ws":
        stream["wsSettings"] = {"path": path, "heartbeatPeriod": 30}
    elif network == "httpupgrade":
        stream["httpupgradeSettings"] = {"path": path}
    elif network == "xhttp":
        stream["xhttpSettings"] = {"path": path, "mode": "auto"}
    blob: dict = {}
    if spec["protocol"] == "vless":
        blob["decryption"] = "none"
    return Inbound(
        tag=str(spec["tag"]),
        protocol=str(spec["protocol"]),
        listen="127.0.0.1",
        port=port,
        network=network,
        security="none",
        remark=str(spec["remark"]),
        settings=blob,
        stream_settings=stream,
        sniffing={"enabled": True, "destOverride": ["http", "tls", "quic"], "routeOnly": True},
    )


async def _seed_content(session: AsyncSession, owner: Admin) -> None:
    created: list[str] = []

    group = (await session.execute(select(Group).order_by(Group.id).limit(1))).scalar_one_or_none()
    if group is None:
        group = Group(name="Aral Default", description="گروه پیش‌فرض که خودکار ساخته شد")
        session.add(group)
        await session.flush()
        created.append("group")

    group_inbound_ids = set(
        (
            await session.execute(
                select(aral_group_inbounds.c.inbound_id).where(
                    aral_group_inbounds.c.group_id == group.id
                )
            )
        )
        .scalars()
        .all()
    )
    existing = {
        inbound.tag: inbound
        for inbound in (await session.execute(select(Inbound))).scalars().unique().all()
    }

    base_port = int(os.getenv("ARAL_LOCAL_PROXY_PORT", "10001"))
    for index, spec in enumerate(DEFAULT_INBOUNDS):
        inbound = existing.get(str(spec["tag"]))
        if inbound is None:
            inbound = _build_default_inbound(spec, base_port + index)
            session.add(inbound)
            await session.flush()
            created.append(str(spec["tag"]))
        if inbound.id not in group_inbound_ids:
            await session.execute(
                insert(aral_group_inbounds).values(group_id=group.id, inbound_id=inbound.id)
            )
            group_inbound_ids.add(inbound.id)

        has_host = (
            await session.execute(select(Host.id).where(Host.inbound_id == inbound.id).limit(1))
        ).first()
        if has_host is None:
            session.add(
                Host(
                    inbound_id=inbound.id,
                    remark=str(spec["remark"]),
                    address=AUTO_ADDRESS,
                    port=443,
                    sni=AUTO_ADDRESS,
                    host_header=AUTO_ADDRESS,
                    path=_inbound_path(inbound),
                    security="tls",
                    alpn="http/1.1",
                    fingerprint=str(spec["fingerprint"]),
                    priority=0,
                )
            )
            created.append(f"{spec['tag']}-host")

    # Extra public ports (TLS + no TLS) and the multi-location sets.  Existing
    # hosts and settings are kept; only missing managed hosts are added.
    from aral.core.locations import sync_location_hosts

    synced = await sync_location_hosts(session)
    if synced.get("created") or synced.get("deleted"):
        created.append(f"hosts+{synced['created']}-{synced['deleted']}")

    first_username = (os.getenv("ARAL_FIRST_USER") or "aral_user1").strip() or "aral_user1"
    user = (await session.execute(select(User).order_by(User.id).limit(1))).scalar_one_or_none()
    if user is None:
        from datetime import timedelta

        from aral.db import utcnow

        user = User(
            username=first_username,
            credentials=new_credentials(),
            status="active",
            data_limit=None,
            used_traffic=0,
            expire_at=utcnow() + timedelta(days=30),
            note="کاربر نمونه که خودکار ساخته شد",
            admin_id=owner.id,
        )
        user.groups.append(group)
        session.add(user)
        created.append("user")

    await session.commit()
    if created:
        logger.info("auto-seeded defaults: %s", ", ".join(created))


async def auto_bootstrap(session: AsyncSession) -> None:
    """Idempotent first-boot setup. Safe to call on every start."""
    if not settings.auto_setup:
        return

    result = await session.execute(select(Admin).order_by(Admin.id).limit(1))
    owner = result.scalar_one_or_none()
    if owner is None:
        username = (os.getenv("ARAL_OWNER_USERNAME") or "admin").strip() or "admin"
        env_password = (os.getenv("ARAL_OWNER_PASSWORD") or "").strip()
        password = env_password or "admin"
        owner = Admin(username=username, password_hash=hash_password(password), role="owner")
        session.add(owner)
        await session.commit()
        await session.refresh(owner)
        if not env_password:
            # Shown once on the login screen and used for the first automatic sign-in.
            await set_setting(session, "login_hint", f"{username} / {password}")
            logger.warning(
                "auto-created owner '%s' with default password '%s'. Change it in Settings.",
                username,
                password,
            )
        else:
            logger.info("auto-created owner '%s' from environment variables", username)

    # server address: env domain wins unless the owner set a manual value
    source = await get_setting(session, "server_address_source", "auto")
    env_domain = detect_env_domain()
    if env_domain and source != "manual":
        await set_setting(session, "server_address", env_domain)

    # Always reconcile the default group / configs / hosts.  Missing pieces are
    # added on upgrades too (for example the extra default protocols), existing
    # ones are never touched.
    owner_row = (await session.execute(select(Admin).order_by(Admin.id).limit(1))).scalar_one_or_none()
    if owner_row is not None:
        await _seed_content(session, owner_row)
    await set_setting(session, "bootstrapped", True)


__all__ = [
    "AUTO_ADDRESS",
    "DEFAULT_INBOUNDS",
    "auto_bootstrap",
    "detect_env_domain",
    "learn_domain",
    "valid_public_host",
]
