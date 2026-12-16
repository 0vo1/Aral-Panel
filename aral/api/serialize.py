from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from aral.core.status import effective_status
from aral.db import Admin, Group, Host, Inbound, Node, User


def parse_dt(value: str | None) -> datetime | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("Invalid datetime; use ISO 8601") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def admin_dict(admin: Admin) -> dict[str, Any]:
    return {
        "id": admin.id,
        "username": admin.username,
        "role": admin.role,
        "status": admin.status,
        "data_limit": admin.data_limit,
        "used_traffic": admin.used_traffic,
        "expires_at": iso(admin.expires_at),
        "sub_title": admin.sub_title,
        "sub_domain": admin.sub_domain,
        "support_url": admin.support_url,
        "custom_variables": admin.custom_variables,
        "created_at": iso(admin.created_at),
        "last_login_at": iso(admin.last_login_at),
    }


def user_dict(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "status": effective_status(user),
        "stored_status": user.status,
        "data_limit": user.data_limit,
        "used_traffic": user.used_traffic,
        "reset_strategy": user.reset_strategy,
        "expire_at": iso(user.expire_at),
        "on_hold_expire_duration": user.on_hold_expire_duration,
        "on_hold_started_at": iso(user.on_hold_started_at),
        "auto_delete_in_days": user.auto_delete_in_days,
        "hwid_limit": user.hwid_limit,
        "note": user.note,
        "sub_token": user.sub_token,
        "subscription_path": f"/sub/{user.sub_token}",
        "credentials": user.credentials,
        "group_ids": [g.id for g in user.groups],
        "groups": [{"id": g.id, "name": g.name} for g in user.groups],
        "admin_id": user.admin_id,
        "admin_username": user.admin.username if user.admin else None,
        "online_at": iso(user.online_at),
        "last_status_change": iso(user.last_status_change),
        "last_reset_at": iso(user.last_reset_at),
        "created_at": iso(user.created_at),
    }


def group_dict(group: Group) -> dict[str, Any]:
    return {
        "id": group.id,
        "name": group.name,
        "description": group.description,
        "is_disabled": group.is_disabled,
        "inbound_ids": [i.id for i in group.inbounds],
        "inbounds": [{"id": i.id, "tag": i.tag} for i in group.inbounds],
        "created_at": iso(group.created_at),
    }


def inbound_dict(inbound: Inbound) -> dict[str, Any]:
    return {
        "id": inbound.id,
        "tag": inbound.tag,
        "protocol": inbound.protocol,
        "listen": inbound.listen,
        "port": inbound.port,
        "network": inbound.network,
        "security": inbound.security,
        "node_id": inbound.node_id,
        "node_name": inbound.node.name if inbound.node else None,
        "remark": inbound.remark,
        "settings": inbound.settings,
        "stream_settings": inbound.stream_settings,
        "sniffing": inbound.sniffing,
        "is_disabled": inbound.is_disabled,
        "group_ids": [g.id for g in inbound.groups],
        "host_count": len(inbound.hosts or []),
        "created_at": iso(inbound.created_at),
    }


def host_dict(host: Host) -> dict[str, Any]:
    return {
        "id": host.id,
        "inbound_id": host.inbound_id,
        "inbound_tag": host.inbound.tag if host.inbound else None,
        "remark": host.remark,
        "address": host.address,
        "port": host.port,
        "sni": host.sni,
        "host_header": host.host_header,
        "path": host.path,
        "security": host.security,
        "alpn": host.alpn,
        "fingerprint": host.fingerprint,
        "location": host.location,
        "is_disabled": host.is_disabled,
        "priority": host.priority,
        "created_at": iso(host.created_at),
    }


def node_dict(node: Node, include_secret: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": node.id,
        "name": node.name,
        "address": node.address,
        "port": node.port,
        "status": node.status,
        "message": node.message,
        "version": node.version,
        "usage_up": node.usage_up,
        "usage_down": node.usage_down,
        "last_seen_at": iso(node.last_seen_at),
        "created_at": iso(node.created_at),
    }
    if include_secret:
        data["secret"] = node.secret
    return data
