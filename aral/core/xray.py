from __future__ import annotations

import json
import os
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.config import settings
from aral.core.status import effective_status
from aral.db import Group, Inbound, User, as_utc, utcnow

API_INBOUND_TAG = "aral-api"
API_PORT = 10085

# Speed-test / "ping" endpoints used by client apps.  The core answers them
# locally from nginx (127.0.0.1:8099) so the shown delay is only phone <-> server.
PING_DOMAINS = [
    "full:www.gstatic.com",
    "full:connectivitycheck.gstatic.com",
    "full:www.google.com",
    "full:clients3.google.com",
    "full:connectivitycheck.android.com",
    "full:cp.cloudflare.com",
]


def _client_entry(protocol: str, inbound: Inbound, user: User) -> dict[str, Any]:
    creds = user.credentials or {}
    if protocol == "vless":
        entry: dict[str, Any] = {"id": creds.get("uuid"), "email": user.username}
        settings_blob = inbound.settings or {}
        flow_map = settings_blob.get("flow")
        if isinstance(flow_map, dict) and flow_map.get(str(user.id)):
            entry["flow"] = flow_map[str(user.id)]
        elif settings_blob.get("user_flow"):
            entry["flow"] = settings_blob["user_flow"]
        return entry
    if protocol == "vmess":
        return {"id": creds.get("uuid"), "email": user.username, "alterId": 0}
    if protocol == "trojan":
        return {"password": creds.get("password"), "email": user.username}
    if protocol == "shadowsocks":
        method = str((inbound.settings or {}).get("method") or "aes-256-gcm").lower()
        return {"method": method, "password": creds.get("ss_password"), "email": user.username}
    return {}


def build_inbound_config(inbound: Inbound, users: list[User]) -> dict[str, Any]:
    proto = inbound.protocol
    base_settings = dict(inbound.settings or {})
    base_settings.pop("flow", None)
    base_settings.pop("user_flow", None)
    clients = [_client_entry(proto, inbound, user) for user in users]
    base_settings["clients"] = [c for c in clients if c]
    if proto == "vless":
        base_settings.setdefault("decryption", "none")
    if proto == "vmess":
        base_settings.pop("clients", None)
        base_settings["clients"] = [c for c in clients if c]
    stream = dict(inbound.stream_settings or {})
    if stream.get("network"):
        stream["network"] = "tcp" if stream["network"] == "raw" else stream["network"]
    sniffing = inbound.sniffing or {"enabled": True, "destOverride": ["http", "tls", "quic"]}
    config: dict[str, Any] = {
        "tag": inbound.tag,
        "listen": inbound.listen or "0.0.0.0",
        "port": inbound.port,
        "protocol": proto,
        "settings": base_settings,
        "streamSettings": stream,
        "sniffing": sniffing,
    }
    return config


def build_xray_config(
    inbounds: list[Inbound], users_by_inbound: dict[int, list[User]], external_proxy_port: int | None = None
) -> dict[str, Any]:
    inbound_configs = [
        build_inbound_config(inbound, users_by_inbound.get(inbound.id, []))
        for inbound in inbounds
        if not inbound.is_disabled
    ]
    outbounds: list[dict[str, Any]] = [
        {
            "tag": "direct",
            "protocol": "freedom",
            "settings": {},
            "streamSettings": {
                "sockopt": {
                    "domainStrategy": "UseIPv4",
                    "tcpNoDelay": True,
                    "tcpKeepAliveIdle": 30,
                    "tcpKeepAliveInterval": 15,
                }
            },
        },
        {"tag": "blocked", "protocol": "blackhole", "settings": {}},
        {"tag": "ping", "protocol": "freedom", "settings": {"redirect": "127.0.0.1:8099"}},
    ]
    api_inbound = {
        "tag": API_INBOUND_TAG,
        "listen": "127.0.0.1",
        "port": API_PORT,
        "protocol": "dokodemo-door",
        "settings": {"address": "127.0.0.1"},
    }
    return {
        "log": {"loglevel": "warning"},
        "dns": {"servers": ["1.1.1.1", "8.8.8.8", "localhost"], "queryStrategy": "UseIPv4"},
        "api": {"tag": "api", "services": ["HandlerService", "LoggerService", "StatsService"]},
        "stats": {},
        "policy": {
            "levels": {
                "0": {"statsUserUplink": True, "statsUserDownlink": True, "handshake": 4, "connIdle": 300}
            }
        },
        "inbounds": inbound_configs + [api_inbound],
        "outbounds": outbounds,
        "routing": {
            "domainStrategy": "AsIs",
            "rules": [
                {"type": "field", "domain": PING_DOMAINS, "port": "80", "outboundTag": "ping"},
                {"type": "field", "inboundTag": [API_INBOUND_TAG], "outboundTag": "api"},
                {"type": "field", "protocol": ["bittorrent"], "outboundTag": "blocked"},
            ],
        },
    }


async def collect_config_for_node(session: AsyncSession, node_id: int | None) -> dict[str, Any]:
    """Build the Xray config for a node (None = panel local node)."""
    stmt = select(Inbound).where(Inbound.is_disabled.is_(False))
    if node_id is None:
        stmt = stmt.where(Inbound.node_id.is_(None))
    else:
        stmt = stmt.where(Inbound.node_id == node_id)
    inbounds = list((await session.execute(stmt)).scalars().unique().all())
    if not inbounds:
        return build_xray_config([], {})

    users_result = await session.execute(select(User))
    users = list(users_result.scalars().unique().all())
    now = utcnow()

    users_by_inbound: dict[int, list[User]] = {}
    for inbound in inbounds:
        group_ids = {g.id for g in (inbound.groups or []) if not g.is_disabled}
        selected: list[User] = []
        if group_ids:
            for user in users:
                if effective_status(user, now) != "active":
                    continue
                if group_ids.intersection({g.id for g in user.groups if not g.is_disabled}):
                    selected.append(user)
        users_by_inbound[inbound.id] = selected
    return build_xray_config(inbounds, users_by_inbound)


def config_version(config: dict[str, Any]) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]


async def write_local_config(config: dict[str, Any]) -> bool:
    """Persist the local core config. Returns True when the content changed."""
    path = settings.xray_config_path
    version = config_version(config)
    version_path = path.with_suffix(".version")
    old_version = version_path.read_text().strip() if version_path.exists() else None
    if old_version == version and path.exists():
        return False
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(config, indent=2, ensure_ascii=False))
    os.replace(tmp, path)
    version_path.write_text(version)
    return True


async def refresh_local_config(session: AsyncSession) -> bool:
    config = await collect_config_for_node(session, None)
    changed = await write_local_config(config)
    try:
        from aral.core.nginx_sync import sync_inbounds_include

        await sync_inbounds_include(session)
    except Exception:  # noqa: BLE001 - edge routing must never block the panel
        import logging

        logging.getLogger("aral.xray").exception("nginx include sync failed")
    return changed


__all__ = [
    "as_utc",
    "build_xray_config",
    "collect_config_for_node",
    "config_version",
    "refresh_local_config",
    "write_local_config",
]
