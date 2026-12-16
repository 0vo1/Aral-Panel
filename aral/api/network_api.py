from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.api.admin_api import audit
from aral.api.deps import get_current_admin, require_staff
from aral.api.schemas import (
    GroupCreate,
    GroupUpdate,
    HostCreate,
    HostUpdate,
    InboundCreate,
    InboundUpdate,
    LocationsUpdate,
    NodeCreate,
    NodeUpdate,
)
from aral.api.serialize import group_dict, host_dict, inbound_dict, node_dict
from aral.core.locations import locations_state, normalize_locations, sync_location_hosts
from aral.core.xray import refresh_local_config
from aral.core.xray_process import xray_process
from aral.db import (
    Admin,
    Group,
    Host,
    Inbound,
    Node,
    aral_group_inbounds,
    aral_user_groups,
    get_session,
    set_setting,
)

router = APIRouter(prefix="/api")

PROTOCOLS = {"vless", "vmess", "trojan", "shadowsocks"}
NETWORKS = {"tcp", "raw", "ws", "grpc", "xhttp", "httpupgrade", "h2", "http"}
SECURITIES = {"none", "tls", "reality"}


async def _apply_core_change(session: AsyncSession) -> None:
    try:
        changed = await refresh_local_config(session)
    except Exception:  # noqa: BLE001
        return
    if changed and xray_process.enabled:
        xray_process.restart()


async def _load_groups(session: AsyncSession, ids: list[int]) -> list[Group]:
    if not ids:
        return []
    rows = (await session.execute(select(Group).where(Group.id.in_(ids)))).scalars().unique().all()
    found = {g.id for g in rows}
    missing = [i for i in ids if i not in found]
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown group ids: {missing}")
    return list(rows)


# ---------------------------- groups ----------------------------------


@router.get("/groups")
async def list_groups(_: Admin = Depends(get_current_admin), session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Group).order_by(Group.id))).scalars().unique().all()
    return [group_dict(g) for g in rows]


@router.post("/groups")
async def create_group(
    body: GroupCreate,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    exists = (await session.execute(select(Group).where(Group.name == body.name.strip()))).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail="Group name already exists")
    group = Group(name=body.name.strip(), description=body.description, is_disabled=body.is_disabled)
    group.inbounds = await _load_groups(session, []) if False else []
    if body.inbound_ids:
        inbounds = (
            await session.execute(select(Inbound).where(Inbound.id.in_(body.inbound_ids)))
        ).scalars().unique().all()
        group.inbounds = list(inbounds)
    session.add(group)
    await session.commit()
    await session.refresh(group)
    await audit(session, actor.id, "group.create", group.name)
    await session.commit()
    await _apply_core_change(session)
    return group_dict(group)


@router.patch("/groups/{group_id}")
async def update_group(
    group_id: int,
    body: GroupUpdate,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    group = await session.get(Group, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Group not found")
    fields = body.model_fields_set
    if "name" in fields and body.name:
        group.name = body.name.strip()
    if "description" in fields:
        group.description = body.description
    if "is_disabled" in fields and body.is_disabled is not None:
        group.is_disabled = body.is_disabled
    if "inbound_ids" in fields and body.inbound_ids is not None:
        inbounds = (
            await session.execute(select(Inbound).where(Inbound.id.in_(body.inbound_ids)))
        ).scalars().unique().all()
        group.inbounds = list(inbounds)
    session.add(group)
    await session.commit()
    await audit(session, actor.id, "group.update", group.name)
    await session.commit()
    await _apply_core_change(session)
    return group_dict(group)


@router.delete("/groups/{group_id}")
async def delete_group(
    group_id: int,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    group = await session.get(Group, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Group not found")
    await session.execute(delete(aral_group_inbounds).where(aral_group_inbounds.c.group_id == group_id))
    await session.execute(delete(aral_user_groups).where(aral_user_groups.c.group_id == group_id))
    await session.delete(group)
    await session.commit()
    await audit(session, actor.id, "group.delete", str(group_id))
    await session.commit()
    await _apply_core_change(session)
    return {"ok": True}


# ---------------------------- inbounds --------------------------------


@router.get("/inbounds")
async def list_inbounds(_: Admin = Depends(get_current_admin), session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Inbound).order_by(Inbound.id))).scalars().unique().all()
    return [inbound_dict(i) for i in rows]


@router.post("/inbounds")
async def create_inbound(
    body: InboundCreate,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    tag = body.tag.strip()
    protocol = body.protocol.lower()
    network = body.network.lower()
    security = body.security.lower()
    if protocol not in PROTOCOLS:
        raise HTTPException(status_code=400, detail=f"Protocol must be one of {sorted(PROTOCOLS)}")
    if network not in NETWORKS:
        raise HTTPException(status_code=400, detail=f"Network must be one of {sorted(NETWORKS)}")
    if security not in SECURITIES:
        raise HTTPException(status_code=400, detail=f"Security must be one of {sorted(SECURITIES)}")
    if (await session.execute(select(Inbound).where(Inbound.tag == tag))).scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Inbound tag already exists")
    if body.node_id is not None and await session.get(Node, body.node_id) is None:
        raise HTTPException(status_code=400, detail="Node not found")
    stream = dict(body.stream_settings or {})
    stream.setdefault("network", network)
    stream.setdefault("security", security)
    settings_blob = dict(body.settings or {})
    if protocol == "shadowsocks":
        settings_blob.setdefault("method", "aes-256-gcm")
        settings_blob.setdefault("network", "tcp,udp")
    inbound = Inbound(
        tag=tag,
        protocol=protocol,
        listen=body.listen,
        port=body.port,
        network=network,
        security=security,
        node_id=body.node_id,
        remark=body.remark,
        settings=settings_blob,
        stream_settings=stream,
        sniffing=body.sniffing or {"enabled": True, "destOverride": ["http", "tls", "quic"]},
        is_disabled=body.is_disabled,
    )
    if body.group_ids:
        groups = (await session.execute(select(Group).where(Group.id.in_(body.group_ids)))).scalars().unique().all()
        inbound.groups = list(groups)
    session.add(inbound)
    await session.commit()
    await session.refresh(inbound)
    await audit(session, actor.id, "inbound.create", inbound.tag)
    await session.commit()
    await _apply_core_change(session)
    return inbound_dict(inbound)


@router.patch("/inbounds/{inbound_id}")
async def update_inbound(
    inbound_id: int,
    body: InboundUpdate,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    inbound = await session.get(Inbound, inbound_id)
    if inbound is None:
        raise HTTPException(status_code=404, detail="Inbound not found")
    fields = body.model_fields_set
    if "protocol" in fields and body.protocol:
        if body.protocol.lower() not in PROTOCOLS:
            raise HTTPException(status_code=400, detail="Unsupported protocol")
        inbound.protocol = body.protocol.lower()
    if "network" in fields and body.network:
        if body.network.lower() not in NETWORKS:
            raise HTTPException(status_code=400, detail="Unsupported network")
        inbound.network = body.network.lower()
        inbound.stream_settings = {**(inbound.stream_settings or {}), "network": inbound.network}
    if "security" in fields and body.security:
        if body.security.lower() not in SECURITIES:
            raise HTTPException(status_code=400, detail="Unsupported security")
        inbound.security = body.security.lower()
        inbound.stream_settings = {**(inbound.stream_settings or {}), "security": inbound.security}
    if "node_id" in fields:
        if body.node_id is not None and await session.get(Node, body.node_id) is None:
            raise HTTPException(status_code=400, detail="Node not found")
        inbound.node_id = body.node_id
    for name in ("tag", "listen", "port", "remark", "settings", "stream_settings", "sniffing", "is_disabled"):
        if name in fields and getattr(body, name) is not None:
            setattr(inbound, name, getattr(body, name))
    if "group_ids" in fields and body.group_ids is not None:
        groups = (await session.execute(select(Group).where(Group.id.in_(body.group_ids)))).scalars().unique().all()
        inbound.groups = list(groups)
    session.add(inbound)
    await session.commit()
    await audit(session, actor.id, "inbound.update", inbound.tag)
    await session.commit()
    await _apply_core_change(session)
    return inbound_dict(inbound)


@router.delete("/inbounds/{inbound_id}")
async def delete_inbound(
    inbound_id: int,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    inbound = await session.get(Inbound, inbound_id)
    if inbound is None:
        raise HTTPException(status_code=404, detail="Inbound not found")
    await session.execute(delete(aral_group_inbounds).where(aral_group_inbounds.c.inbound_id == inbound_id))
    await session.delete(inbound)
    await session.commit()
    await audit(session, actor.id, "inbound.delete", str(inbound_id))
    await session.commit()
    await _apply_core_change(session)
    return {"ok": True}


# ---------------------------- hosts -----------------------------------


@router.get("/hosts")
async def list_hosts(
    inbound_id: int | None = None,
    _: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(Host).order_by(Host.inbound_id, Host.priority, Host.id)
    if inbound_id is not None:
        stmt = stmt.where(Host.inbound_id == inbound_id)
    rows = (await session.execute(stmt)).scalars().unique().all()
    return [host_dict(h) for h in rows]


@router.post("/hosts")
async def create_host(
    body: HostCreate,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    if await session.get(Inbound, body.inbound_id) is None:
        raise HTTPException(status_code=400, detail="Inbound not found")
    host = Host(**body.model_dump())
    session.add(host)
    await session.commit()
    await session.refresh(host)
    await audit(session, actor.id, "host.create", host.remark)
    await session.commit()
    await _apply_core_change(session)
    return host_dict(host)


@router.patch("/hosts/{host_id}")
async def update_host(
    host_id: int,
    body: HostUpdate,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    host = await session.get(Host, host_id)
    if host is None:
        raise HTTPException(status_code=404, detail="Host not found")
    if "location" in body.model_fields_set and body.location != host.location:
        # a hand-edited host no longer belongs to the managed location set
        host.auto_key = None
    for name in body.model_fields_set:
        setattr(host, name, getattr(body, name))
    session.add(host)
    await session.commit()
    await audit(session, actor.id, "host.update", host.remark)
    await session.commit()
    await _apply_core_change(session)
    return host_dict(host)


@router.delete("/hosts/{host_id}")
async def delete_host(
    host_id: int,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    host = await session.get(Host, host_id)
    if host is None:
        raise HTTPException(status_code=404, detail="Host not found")
    await session.delete(host)
    await session.commit()
    await audit(session, actor.id, "host.delete", str(host_id))
    await session.commit()
    await _apply_core_change(session)
    return {"ok": True}


# ---------------------------- locations -------------------------------


@router.get("/locations")
async def get_locations(
    _: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
):
    return await locations_state(session)


@router.put("/locations")
async def save_locations(
    body: LocationsUpdate,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    if body.multi_location is not None:
        await set_setting(session, "multi_location", bool(body.multi_location))
    if body.locations is not None:
        cleaned = normalize_locations([item.model_dump() for item in body.locations])
        await set_setting(session, "locations", cleaned)
    await sync_location_hosts(session)
    await session.commit()
    await audit(session, actor.id, "locations.update")
    await session.commit()
    await _apply_core_change(session)
    return await locations_state(session)


# ---------------------------- nodes -----------------------------------


@router.get("/nodes")
async def list_nodes(admin: Admin = Depends(get_current_admin), session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Node).order_by(Node.id))).scalars().all()
    return [node_dict(n, include_secret=admin.role == "owner") for n in rows]


@router.post("/nodes")
async def create_node(
    body: NodeCreate,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    exists = (await session.execute(select(Node).where(Node.name == body.name.strip()))).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail="Node name already exists")
    node = Node(name=body.name.strip(), address=body.address.strip(), port=body.port)
    session.add(node)
    await session.commit()
    await session.refresh(node)
    await audit(session, actor.id, "node.create", node.name)
    await session.commit()
    return node_dict(node, include_secret=True)


@router.patch("/nodes/{node_id}")
async def update_node(
    node_id: int,
    body: NodeUpdate,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    node = await session.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="Node not found")
    fields = body.model_fields_set
    if "name" in fields and body.name:
        node.name = body.name.strip()
    if "address" in fields and body.address:
        node.address = body.address.strip()
    if "port" in fields:
        node.port = body.port
    if "status" in fields and body.status:
        if body.status not in {"connecting", "disabled", "error"}:
            raise HTTPException(status_code=400, detail="Allowed statuses: connecting, disabled, error")
        node.status = body.status
    session.add(node)
    await session.commit()
    await audit(session, actor.id, "node.update", node.name)
    await session.commit()
    return node_dict(node, include_secret=actor.role == "owner")


@router.delete("/nodes/{node_id}")
async def delete_node(
    node_id: int,
    actor: Admin = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
):
    node = await session.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="Node not found")
    await session.delete(node)
    await session.commit()
    await audit(session, actor.id, "node.delete", str(node_id))
    await session.commit()
    await _apply_core_change(session)
    return {"ok": True}
