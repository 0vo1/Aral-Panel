"""Zero-touch bootstrap: make a fresh deploy ready without manual steps.

On the first boot the panel creates:
  - an owner account (admin / admin by default, or env ARAL_OWNER_USERNAME / ARAL_OWNER_PASSWORD)
  - a default group, VLESS+WS inbound and edge host that follow the detected domain
  - one demo user so a subscription link works immediately

The public domain is taken from the platform env vars when present, and is
otherwise learned from the Host header of the first real visit.
"""

from __future__ import annotations

import logging
import os
import re
import secrets

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.config import settings
from aral.core.status import new_credentials
from aral.db import Admin, Group, Host, Inbound, User, aral_group_inbounds, get_setting, set_setting
from aral.security import hash_password

logger = logging.getLogger("aral.autoboot")

AUTO_ADDRESS = "@auto"

_DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_SKIP_HOSTS = {
    "healthcheck.railway.app",
    "localhost",
    "127.0.0.1",
}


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


async def _seed_content(session: AsyncSession, owner: Admin) -> None:
    group = (await session.execute(select(Group).order_by(Group.id).limit(1))).scalar_one_or_none()
    created: list[str] = []
    if group is None:
        group = Group(name="Aral Default", description="گروه پیش‌فرض که خودکار ساخته شد")
        session.add(group)
        await session.flush()
        created.append("group")

    inbound = (await session.execute(select(Inbound).order_by(Inbound.id).limit(1))).scalar_one_or_none()
    if inbound is None:
        path = f"/aral-{secrets.token_hex(4)}"
        inbound = Inbound(
            tag="aral-vless-ws",
            protocol="vless",
            listen="0.0.0.0",
            port=int(os.getenv("ARAL_LOCAL_PROXY_PORT", "10001")),
            network="ws",
            security="tls",
            remark="Aral VLESS WS",
            settings={"decryption": "none"},
            # Local core listens as plain WS; the edge host below adds TLS for the links.
            stream_settings={"network": "ws", "security": "none", "wsSettings": {"path": path}},
            sniffing={"enabled": True, "destOverride": ["http", "tls", "quic"]},
        )
        session.add(inbound)
        await session.flush()
        await session.execute(
            insert(aral_group_inbounds).values(group_id=group.id, inbound_id=inbound.id)
        )
        created.append("inbound")

    host = (
        await session.execute(select(Host).where(Host.inbound_id == inbound.id).order_by(Host.id).limit(1))
    ).scalar_one_or_none()
    if host is None:
        ws_path = ((inbound.stream_settings or {}).get("wsSettings") or {}).get("path") or "/aral"
        host = Host(
            inbound_id=inbound.id,
            remark="Aral Edge",
            address=AUTO_ADDRESS,
            port=443,
            sni=AUTO_ADDRESS,
            host_header=AUTO_ADDRESS,
            path=ws_path,
            security="tls",
            alpn="http/1.1",
            fingerprint="chrome",
            priority=0,
        )
        session.add(host)
        created.append("host")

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

    result = await session.execute(select(Admin).limit(1))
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

    done = await get_setting(session, "bootstrapped")
    if not done:
        owner_row = (await session.execute(select(Admin).order_by(Admin.id).limit(1))).scalar_one_or_none()
        if owner_row is not None:
            await _seed_content(session, owner_row)
        await set_setting(session, "bootstrapped", True)


__all__ = ["AUTO_ADDRESS", "auto_bootstrap", "detect_env_domain", "learn_domain", "valid_public_host"]
