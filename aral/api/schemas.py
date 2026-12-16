from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class SetupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=6, max_length=128)


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6, max_length=128)


class AdminCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    role: str = "admin"
    status: str = "active"
    data_limit: int | None = None
    expires_at: str | None = None
    sub_title: str | None = None
    sub_domain: str | None = None
    support_url: str | None = None
    custom_variables: dict[str, Any] | None = None


class AdminUpdate(BaseModel):
    password: str | None = None
    role: str | None = None
    status: str | None = None
    data_limit: int | None = None
    expires_at: str | None = None
    sub_title: str | None = None
    sub_domain: str | None = None
    support_url: str | None = None
    custom_variables: dict[str, Any] | None = None


class ApiKeyCreate(BaseModel):
    name: str = "key"
    scopes: list[str] = Field(default_factory=lambda: ["*"])
    expires_at: str | None = None


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    data_limit: int | None = None
    expire_at: str | None = None
    reset_strategy: str = "no_reset"
    on_hold_expire_duration: int | None = None
    auto_delete_in_days: int | None = None
    hwid_limit: int | None = None
    note: str | None = None
    group_ids: list[int] = Field(default_factory=list)
    status: str | None = None
    credentials: dict[str, Any] | None = None


class UserUpdate(BaseModel):
    data_limit: int | None = None
    expire_at: str | None = None
    reset_strategy: str | None = None
    on_hold_expire_duration: int | None = None
    auto_delete_in_days: int | None = None
    hwid_limit: int | None = None
    note: str | None = None
    group_ids: list[int] | None = None
    status: str | None = None
    credentials: dict[str, Any] | None = None


class GroupCreate(BaseModel):
    name: str
    description: str | None = None
    is_disabled: bool = False
    inbound_ids: list[int] = Field(default_factory=list)


class GroupUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    is_disabled: bool | None = None
    inbound_ids: list[int] | None = None


class InboundCreate(BaseModel):
    tag: str
    protocol: str
    listen: str = "0.0.0.0"
    port: int
    network: str = "tcp"
    security: str = "none"
    node_id: int | None = None
    remark: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    stream_settings: dict[str, Any] = Field(default_factory=dict)
    sniffing: dict[str, Any] = Field(default_factory=dict)
    is_disabled: bool = False
    group_ids: list[int] = Field(default_factory=list)


class InboundUpdate(BaseModel):
    tag: str | None = None
    protocol: str | None = None
    listen: str | None = None
    port: int | None = None
    network: str | None = None
    security: str | None = None
    node_id: int | None = None
    remark: str | None = None
    settings: dict[str, Any] | None = None
    stream_settings: dict[str, Any] | None = None
    sniffing: dict[str, Any] | None = None
    is_disabled: bool | None = None
    group_ids: list[int] | None = None


class HostCreate(BaseModel):
    inbound_id: int
    remark: str
    address: str
    port: int | None = None
    sni: str | None = None
    host_header: str | None = None
    path: str | None = None
    security: str | None = None
    alpn: str | None = None
    fingerprint: str | None = None
    location: str | None = None
    is_disabled: bool = False
    priority: int = 0


class HostUpdate(BaseModel):
    remark: str | None = None
    address: str | None = None
    port: int | None = None
    sni: str | None = None
    host_header: str | None = None
    path: str | None = None
    security: str | None = None
    alpn: str | None = None
    fingerprint: str | None = None
    location: str | None = None
    is_disabled: bool | None = None
    priority: int | None = None


class LocationItem(BaseModel):
    code: str
    name: str
    flag: str | None = None
    address: str | None = None
    sni: str | None = None
    enabled: bool = True


class LocationsUpdate(BaseModel):
    multi_location: bool | None = None
    locations: list[LocationItem] | None = None


class ScannerStart(BaseModel):
    link: str
    cidr: str | None = None
    concurrency: int | None = None


class ScannerApply(BaseModel):
    link: str
    ips: list[str] = Field(default_factory=list)


class NodeCreate(BaseModel):
    name: str
    address: str
    port: int | None = None


class NodeUpdate(BaseModel):
    name: str | None = None
    address: str | None = None
    port: int | None = None
    status: str | None = None


class SettingsUpdate(BaseModel):
    server_address: str | None = None
    sub_title: str | None = None
    support_url: str | None = None
    sub_update_interval_hours: int | None = None


class UsageEntry(BaseModel):
    up: int = 0
    down: int = 0


class UsageReport(BaseModel):
    users: dict[str, UsageEntry] = Field(default_factory=dict)
    online: list[str] = Field(default_factory=list)
