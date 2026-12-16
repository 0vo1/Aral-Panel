from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    event,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from aral.config import settings

UTC = UTC


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


aral_user_groups = Table(
    "aral_user_groups",
    Base.metadata,
    Column("user_id", ForeignKey("aral_users.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", ForeignKey("aral_groups.id", ondelete="CASCADE"), primary_key=True),
)

aral_group_inbounds = Table(
    "aral_group_inbounds",
    Base.metadata,
    Column("group_id", ForeignKey("aral_groups.id", ondelete="CASCADE"), primary_key=True),
    Column("inbound_id", ForeignKey("aral_inbounds.id", ondelete="CASCADE"), primary_key=True),
)


class Admin(Base):
    __tablename__ = "aral_admins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="admin")  # owner | admin | reseller
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | disabled
    data_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)  # reseller quota
    used_traffic: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sub_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sub_domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    support_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    custom_variables: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    users: Mapped[list["User"]] = relationship(back_populates="admin", cascade="all, delete-orphan")


class ApiKey(Base):
    __tablename__ = "aral_api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("aral_admins.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64), default="key")
    prefix: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    key_hash: Mapped[str] = mapped_column(String(64))
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Group(Base):
    __tablename__ = "aral_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    inbounds: Mapped[list["Inbound"]] = relationship(
        secondary=aral_group_inbounds, back_populates="groups", lazy="selectin"
    )
    users: Mapped[list["User"]] = relationship(secondary=aral_user_groups, back_populates="groups")


class Inbound(Base):
    __tablename__ = "aral_inbounds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tag: Mapped[str] = mapped_column(String(64), unique=True)
    protocol: Mapped[str] = mapped_column(String(16))  # vless | vmess | trojan | shadowsocks
    listen: Mapped[str] = mapped_column(String(64), default="0.0.0.0")
    port: Mapped[int] = mapped_column(Integer)
    network: Mapped[str] = mapped_column(String(16), default="tcp")  # tcp | ws | grpc | xhttp
    security: Mapped[str] = mapped_column(String(16), default="none")  # none | tls | reality
    node_id: Mapped[int | None] = mapped_column(ForeignKey("aral_nodes.id", ondelete="SET NULL"), nullable=True)
    remark: Mapped[str | None] = mapped_column(String(128), nullable=True)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # xray inbound settings
    stream_settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # xray streamSettings
    sniffing: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    is_disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    groups: Mapped[list[Group]] = relationship(
        secondary=aral_group_inbounds, back_populates="inbounds", lazy="selectin"
    )
    hosts: Mapped[list["Host"]] = relationship(
        back_populates="inbound", cascade="all, delete-orphan", lazy="selectin"
    )
    node: Mapped["Node | None"] = relationship(lazy="selectin")


class Host(Base):
    __tablename__ = "aral_hosts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    inbound_id: Mapped[int] = mapped_column(ForeignKey("aral_inbounds.id", ondelete="CASCADE"), index=True)
    remark: Mapped[str] = mapped_column(String(128))
    address: Mapped[str] = mapped_column(String(255))
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sni: Mapped[str | None] = mapped_column(String(255), nullable=True)
    host_header: Mapped[str | None] = mapped_column(String(255), nullable=True)
    path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    security: Mapped[str | None] = mapped_column(String(16), nullable=True)
    alpn: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    location: Mapped[str | None] = mapped_column(String(32), nullable=True)
    auto_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    inbound: Mapped[Inbound] = relationship(back_populates="hosts", lazy="selectin")


class Node(Base):
    __tablename__ = "aral_nodes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    address: Mapped[str] = mapped_column(String(255))
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    secret: Mapped[str] = mapped_column(String(128), default=lambda: secrets.token_urlsafe(32))
    status: Mapped[str] = mapped_column(String(16), default="connecting")  # connected | connecting | error | disabled
    message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    usage_up: Mapped[int] = mapped_column(Integer, default=0)
    usage_down: Mapped[int] = mapped_column(Integer, default=0)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    __tablename__ = "aral_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    credentials: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # {"uuid": ..., "password": ...}
    status: Mapped[str] = mapped_column(String(16), default="active")
    data_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)  # bytes
    used_traffic: Mapped[int] = mapped_column(Integer, default=0)
    reset_strategy: Mapped[str] = mapped_column(String(16), default="no_reset")  # no_reset|daily|weekly|monthly
    expire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    on_hold_expire_duration: Mapped[int | None] = mapped_column(Integer, nullable=True)  # seconds
    on_hold_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auto_delete_in_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hwid_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sub_token: Mapped[str] = mapped_column(String(64), unique=True, index=True, default=lambda: secrets.token_urlsafe(24))
    sub_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    online_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status_change: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_reset_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    admin_id: Mapped[int | None] = mapped_column(ForeignKey("aral_admins.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    admin: Mapped[Admin | None] = relationship(back_populates="users", lazy="selectin")
    groups: Mapped[list[Group]] = relationship(secondary=aral_user_groups, back_populates="users", lazy="selectin")
    usage_logs: Mapped[list["UsageLog"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class UsageLog(Base):
    __tablename__ = "aral_usage_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("aral_users.id", ondelete="CASCADE"), index=True)
    used_traffic_at_reset: Mapped[int] = mapped_column(Integer, default=0)
    reset_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(back_populates="usage_logs")


class NodeUsage(Base):
    __tablename__ = "aral_node_usages"
    __table_args__ = (UniqueConstraint("node_id", "user_id", name="uq_aral_node_user_usage"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("aral_nodes.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("aral_users.id", ondelete="CASCADE"), index=True)
    used_traffic: Mapped[int] = mapped_column(Integer, default=0)


class Setting(Base):
    __tablename__ = "aral_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON, nullable=True)


class AuditLog(Base):
    __tablename__ = "aral_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(128), nullable=True)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_pre_ping=not settings.is_sqlite,
)

if settings.is_sqlite:

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragma(dbapi_connection, _record) -> None:  # pragma: no cover - driver level
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session():
    async with SessionLocal() as session:
        yield session


def _add_missing_columns(sync_conn) -> None:
    """Tiny in-place migration for databases created by older versions."""
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy import text

    inspector = sa_inspect(sync_conn)
    if "aral_hosts" not in inspector.get_table_names():
        return
    columns = {col["name"] for col in inspector.get_columns("aral_hosts")}
    for name, ddl in (("location", "VARCHAR(32)"), ("auto_key", "VARCHAR(64)")):
        if name not in columns:
            sync_conn.execute(text(f"ALTER TABLE aral_hosts ADD COLUMN {name} {ddl}"))


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)


async def get_setting(session: AsyncSession, key: str, default: Any = None) -> Any:
    row = await session.get(Setting, key)
    return row.value if row is not None else default


async def set_setting(session: AsyncSession, key: str, value: Any) -> None:
    row = await session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value
    await session.commit()


async def is_initialized(session: AsyncSession) -> bool:
    result = await session.execute(select(Admin.id).limit(1))
    return result.first() is not None


def days_from_strategy(strategy: str) -> int | None:
    return {"daily": 1, "weekly": 7, "monthly": 30}.get(strategy)


__all__ = [
    "Admin",
    "ApiKey",
    "AuditLog",
    "Base",
    "Group",
    "Host",
    "Inbound",
    "Node",
    "NodeUsage",
    "SessionLocal",
    "Setting",
    "UsageLog",
    "User",
    "aral_group_inbounds",
    "aral_user_groups",
    "as_utc",
    "days_from_strategy",
    "engine",
    "get_session",
    "get_setting",
    "init_db",
    "is_initialized",
    "set_setting",
    "utcnow",
]
