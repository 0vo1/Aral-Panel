# ARAL — Pre-Implementation Audit

Date: 2026-12-15
Primary reference: `PasarGuard/panel` (v5.6.0, reviewed at `490e133` of the local mirror).
Secondary reference: `0vo1/Aral-Panel` (the connected ARAL repository).

> Note about the second reference: `0vo1/Aral-Panel` contained only a one-line
> `README.md` at audit time (`git ls-remote` showed a single branch `main`, one
> commit). No custom backend, Dockerfile, Railway config, nginx config, watchdog,
> subscription code or frontend exists in it to study. Every "ARAL-specific"
> item in the brief is therefore **missing from the second reference**, and this
> audit treats the brief's list (Railway deploy, Dockerfile, startup scripts,
> process supervision, nginx, watchdogs, persistent storage, custom subscription)
> as the ARAL requirement set that the new implementation must supply itself.

---

## 1. Combined feature inventory

| Area | PasarGuard capability | ARAL repository | In new ARAL |
|---|---|---|---|
| Auth | Admin login (JWT), passkeys (WebAuthn), API keys, roles/permissions, status active/disabled/limited | None | Admin JWT login, API keys, roles (owner/admin/reseller), status, token-version logout |
| Admins | Admin CRUD, usage quota, traffic logs, Telegram/Discord links, branding fields (sub template/domain/title/support), notification enable, custom variables | None | Admin CRUD, quota/data limit, branding (sub title, domain, support URL), custom variables |
| Users | Username, proxy credentials, status, data limit, expiry, reset strategy (no/daily/weekly/monthly), on-hold timer, auto-delete, HWID limit, HWID devices, notes, online time, next plan, templates | None | Users CRUD, credentials, status, data limit, expiry, reset strategy, on-hold start, auto-delete days, HWID limit, notes, own-subscription revoke |
| Groups (plans) | Many-to-many users↔groups, inbounds↔groups, disabled state | None | Same many-to-many model; disabled groups excluded from subs |
| Inbounds | Protocols vless/vmess/trojan/shadowsocks/wireguard/hysteria, tag, port, network (tcp/ws/grpc/xhttp/kcp/quic), TLS/Reality, sniffing, per-inbound settings JSON, bound to nodes | None | Inbounds on protocols vless/vmess/trojan/shadowsocks; network tcp/ws/grpc/xhttp; TLS/Reality fields; node binding; full settings JSON kept |
| Hosts | Host records per inbound: remark, address, port, SNI, Host header, path, security, ALPN, fingerprint, status per user status, random UA | None | Host records per inbound with those fields; fallback to node address |
| Nodes | Separate node worker (`ROLE=node`), NATS-based core sync, node status/heartbeat, per-node usage, stats, separate core configs | None | Own signed-HTTP agent protocol (`/agent/v1/*`), heartbeat, status, per-node usage, config distribution, agent script |
| Core | Xray config builder, gRPC control, WireGuard, multiple core configs | None | Xray JSON config builder written to persistent volume; local Xray process supervision (if binary present); config versioning |
| Subscription | Formats: links, xray JSON, clash, clash-meta, sing-box, outline, wireguard; UA templating, config cache, update buffer, subscription headers | None | Formats: links (base64 + plain), clash, sing-box, xray JSON; headers `Subscription-Userinfo`, `Profile-Title`, `Profile-Update-Interval`, `Support-Url`; custom branding per admin |
| Traffic | Per-user and per-node usage recording, reset logs, cron jobs (reset, expire, cleanup, node stats, notifications) | None | Signed usage upload from agents, reset logs, background enforcement loop (expiry, data limit, reset strategies, auto-delete, node offline marking) |
| Deploy | Dockerfile (uv), start.sh roles, healthcheck.sh, NATS optional | None | Dockerfile (pip), start.sh with migrate + watchdog loop, healthcheck.sh, nginx config, railway.json, volume `/data` |
| Frontend | React + Vite dashboard in `dashboard/` | None | New original vanilla JS SPA (own layout/design, Persian RTL), not derived from PasarGuard's React code |
| Telegram bot / notifications | aiogram bot, Telegram/Discord/webhook notifications, reminders | None | **Not implemented** (listed as follow-up; due to scope) |
| Passkeys | WebAuthn | None | **Not implemented** (follow-up) |

---

## 2. Architecture comparison

### PasarGuard
- Python 3.14, FastAPI, SQLAlchemy 2 async, Alembic, pydantic-settings, uv.
- Multi-role processes: `all-in-one`, `node`, `scheduler` (`ROLE` env).
- Panel ↔ node communication over **NATS** (optional) with RPC, KV and worker-sync subjects; node bridge package `pasarguard-node-bridge`.
- Xray gRPC control through the node bridge; core config is a merged Xray JSON document.
- React Router + Vite dashboard, built into the Python image.
- Broad notification subsystem (Telegram, Discord, webhooks).

### `0vo1/Aral-Panel`
- Empty. Nothing to compare.

### New ARAL (original design)
- **No runtime dependency on either reference**; code, schema, API paths, node protocol and UI are new.
- Single Python application (`aral/`) with FastAPI + SQLAlchemy 2 async + pydantic.
- **Own node protocol**: HTTP + HMAC-SHA256 signatures (no NATS). Agents pull desired config, push heartbeat and usage. The panel is usable standalone (single node, inbounds with `node_id = null`).
- **Own database schema** (`aral_*` tables, own column names) — no migration/import path from PasarGuard tables (see §5).
- Background scheduler loop inside the web process (single-process deployment friendly, e.g. Railway).
- Original frontend: framework-free SPA (`web/`) with its own visual identity (deep navy/teal, RTL Persian), served by the app. No PasarGuard frontend code reused.
- Deployment: Dockerfile, `start.sh` with watchdog restart loop, healthcheck, optional nginx reverse proxy config, Railway config, persistent `/data` volume.

---

## 3. ARAL-specific customization inventory

The `0vo1/Aral-Panel` repository has **no** customizations (empty repo).
Required ARAL capabilities inferred from the brief, all built new:

1. Railway-friendly single-process deployment.
2. Dockerfile + `start.sh` startup with DB bootstrap.
3. Process supervision and recovery (watchdog loop in `start.sh`; restart on crash).
4. Nginx reverse-proxy configuration (for deployments that front the app with nginx; Railway uses its own edge).
5. Health monitoring endpoint `/health` + `healthcheck.sh`.
6. Persistent storage via `ARAL_DATA_DIR` (default `/data`): SQLite DB, JWT secret, generated Xray config, core version marker.
7. Custom subscription layer: branded subscription headers, per-admin sub domain/title/support URL, links/clash/sing-box/xray formats.
8. Optional local Xray supervision (binary path via `XRAY_BINARY`).

---

## 4. Railway deployment dependency map

| Need | Source | Notes |
|---|---|---|
| Port | `PORT` env (Railway sets it) | App binds `0.0.0.0:$PORT` |
| Database | `DATABASE_URL` (Railway Postgres) or SQLite in `/data` | `postgres://`/`postgresql://` auto-converted to asyncpg DSN |
| Persistent volume | `/data` (`ARAL_DATA_DIR`) | SQLite file, secret, xray config, state. Required if no Postgres |
| HTTP | Railway edge TLS | Nginx config is optional and off by default |
| Proxies | `TRUSTED_PROXY_HEADERS` | Enables real client IP behind proxy |
| Node agents | Outbound HTTP from agent to panel | Same `ARAL_NODE_TOKEN` protocol; agent runs outside Railway |
| Secrets | `ARAL_SECRET_KEY` optional; auto-generated into `/data` | Node secrets are generated per node |

No build-time dependency on the browser toolchain: the frontend is static files.

---

## 5. Database and persistence compatibility analysis

- PasarGuard uses tables `admins`, `users`, `inbounds`, `hosts`, `nodes`, `groups`, `settings`, `jwt`, ... with Alembic migrations.
- ARAL uses a new schema: `aral_admins`, `aral_api_keys`, `aral_users`, `aral_groups`, `aral_group_inbounds`, `aral_user_groups`, `aral_inbounds`, `aral_hosts`, `aral_nodes`, `aral_node_usages`, `aral_usage_logs`, `aral_settings`, `aral_audit_logs`.
- **No drop-in data import** from a PasarGuard database is included. The column semantics differ (for example group membership, per-admin roles, node auth). A one-off importer is listed as a follow-up.
- Persistence: SQLite file by default (works on a Railway volume at `/data`); PostgreSQL supported through `DATABASE_URL` with asyncpg. Schema is created at startup (`create_all`, idempotent); no Alembic needed for the initial schema.
- Timestamps are stored in UTC.

---

## 6. Missing, conflicting, or possibly broken features

| Item | Status | Decision |
|---|---|---|
| Custom ARAL repo state | Missing (empty repo) | Built from scratch; documented here |
| Telegram bot / Discord / webhook notifications | Not in new build | Out of scope for this pass; follow-up |
| Passkeys/WebAuthn | Not in new build | Follow-up |
| Hysteria / WireGuard inbounds | Not in new build | Follow-up (Xray VLESS/VMess/Trojan/Shadowsocks included) |
| Direct Xray gRPC user injection | Not implemented as gRPC | Panel generates full config and restarts/marks core version; agents apply whole config. Safer, simpler, no extra proto dependency |
| NATS clustering | Not in new build | Replaced by signed HTTP agent protocol |
| PasarGuard DB import | Not implemented | Follow-up |
| HWID device tracking (per-device list) | Limit field only, no device table | Follow-up |
| Multi-node configs (core configs per node) | Single global config template per inbound set | Follow-up |

---

## 7. Final implementation blueprint

### Backend (`aral/`)
- `config.py` — environment settings.
- `db.py` — SQLAlchemy async engine, models, session, init.
- `security.py` — bcrypt, JWT, API keys, node HMAC.
- `core/status.py` — effective user status, traffic/reset logic, settings access.
- `core/links.py` — share links (vless/vmess/trojan/ss), Clash YAML, sing-box JSON.
- `core/subscription.py` — subscription builder + headers/branding.
- `core/xray.py` — Xray config generation for an inbound set and active users.
- `core/nodes.py` — node desired-config and usage application.
- `scheduler.py` — periodic enforcement, resets, cleanup, core config refresh.
- `api/` — routes: setup, auth, admins, api-keys, users, groups, inbounds, hosts, nodes, subscriptions, settings, stats, agent protocol.
- `main.py` — app factory, startup, static SPA, `/health`.
- `agent.py` — standalone node agent (pull config, heartbeat, report usage, supervise Xray).

### Frontend (`web/`)
- Original SPA: `index.html`, `style.css`, `app.js`. Views: setup, login, overview, users, groups, inbounds, hosts, nodes, admins, settings. Persian RTL UI. Token auth.

### Deployment
- `Dockerfile`, `start.sh` (watchdog loop), `healthcheck.sh`, `deploy/nginx.conf`, `railway.json`, `.env.example`, `.dockerignore`, `requirements.txt`.

### Verification
- Start the server locally, run setup, create admin/group/inbound/host/user, fetch subscription in all formats, post signed node usage, check enforcement. (Results recorded in the final report.)
