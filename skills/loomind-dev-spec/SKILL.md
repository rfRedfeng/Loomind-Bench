---
name: loomind-dev-spec
description: Technical architecture specification for extending Loomind v2 (FastAPI, Jinja2, SQLite WAL, MCP 2.0 MCPServer, auth/CSRF, modern web standards, W3C WebMCP, and isolated plugins).
---

# Loomind v2 Developer Specification

## 1. Layered Architecture & Isolation

- `loomind_bench/` — Public core package (zero personal paths, tokens, domains, or private project data).
- `plugins/` — Standalone parameter-free collectors (`git-tracker`, `usage-tracker`, `optional/*`) pushing via `POST /api/v1/ingest/{plugin_id}`.
- `skills/` — Agent capabilities and setup playbooks.
- `examples/demo/` — Self-contained sample configuration and seed data.
- `instance/` & `.venv/` — Gitignored private configuration (`site.json`), SQLite database (`loomind.db`), private custom templates (`instance/pages/`), custom CSS (`instance/static/`), and isolated virtual environment.

Verify open-source cleanliness anytime with:

```bash
.venv/bin/python -m loomind_bench export-oss --out /tmp/loomind-oss --force
```

## 2. Core Module Map

| Module | Responsibility |
|---|---|
| `loomind_bench/config.py` | `SiteConfig`, `AuthConfig`, `CustomPageConfig`, module toggles, plugin IDs, alias map, redaction rules |
| `loomind_bench/schemas.py` | Single-source Pydantic v2 request schemas for REST & validation |
| `loomind_bench/validator.py` | Objective style validation (`StyleValidationError`) and text redaction |
| `loomind_bench/events.py` | Thread-safe asyncio `EventBus` feeding `/api/v1/stream` SSE clients |
| `loomind_bench/db.py` | SQLite WAL store, `BEGIN IMMEDIATE` transactions, claim TTL, merged timeline |
| `loomind_bench/seed.py` | JSON seed importer (`seed_from_json`) for demos and custom workspaces |
| `loomind_bench/mcp_server.py` | MCP SDK v2 `MCPServer` (with v1 `FastMCP` fallback), `get_mcp_runtime_info()`, `build_mcp_http_app()`, 10 tools + 2 resources |
| `loomind_bench/auth.py` | Dual-role token resolution (`read` / `write`), CSRF checks, `MCPAuthASGIApp` |
| `loomind_bench/web_render.py` | Safe Markdown filter (`md_to_html`), nav context, calendar & usage view models |
| `loomind_bench/server.py` | FastAPI app factory mounting `/static`, `/mcp`, SSE, CORS & security headers, REST API, and HTML pages |

## 3. SQLite Schema Overview

- `projects`: Core project fields (`slug PK`, `status`, `is_main`, `agent_claimable`, `parent`, `doing`, `next`, `visibility`) plus detail JSON columns (`blocks_json`, `issues_json`, `resources_json`).
- `claims`: Active leases (`slug PK`, `claimed_by`, `note`, `claimed_at`, `expires_at`). All mutations use `isolation_level=None` + `BEGIN IMMEDIATE` and purge expired rows (`expires_at <= now_ts`) atomically before checking conflicts.
- `events`: Append-only timeline (`claim`, `release`, `progress`, `idea`, `decision`) indexed on `(slug, created_ts DESC)` and `(created_ts DESC)`.
- `decisions`: Open/closed decisions (`id PK`, `project_slug`, `blocking`, `options_json`).
- `ideas` + `idea_notes`: Unified idea metadata, summary, markdown body, and discussion notes.
- `actions`: Action checklist items linked via `project_slug`.
- `plugin_data`: Latest JSON snapshot per `plugin_id` (`desktop-git`, `legacy-evidence`, `usage-tracker`, …).
- `plugin_registry` / `plugin_runtime` / `plugin_reports`: Registration (name, heartbeat, staleness), live health counters, and append-only report history keyed by `report_id`.
- `source_runtime`: Per-source freshness and failure streaks, bound to a plugin by `plugins/PROTOCOL.md` registration.
- `site_kv`: Extension/KV payloads (`schedule`, `sources`, `project_types`, plus arbitrary keys backing `custom_pages`).

### Activity feed composition

`/activity` merges three layers inside `get_timeline()`:

1. `events` rows — claim / progress / idea / decision / schedule writes (carry `HH:MM`).
2. Collector `activities[]` — git commits; each item needs `date` **and** `at` (`HH:MM`) or the UI falls back to the bare date.
3. `plugin_reports` — aggregated **per day per plugin** (`采集上报 N 次`, failures surfaced inline). Never emit one row per ingest or the feed floods.

Collectors that emit time series MUST sort before slicing: JSON object key order is insertion order, not chronological. `dict(list(days.items())[-21:])` silently yields the *oldest* 21 entries.

## 3.5 Collector Protocol

External data sources never touch the core. They register, then push snapshots:

```
POST /api/v1/plugins/{plugin_id}/register   # idempotent upsert; binds sources
POST /api/v1/ingest/{plugin_id}             # report: report_id, status, data_at, payload
```

- Client helper: `plugins/collector_sdk.py` (`build_report` + `deliver`, stdlib only, retries with the **same** `report_id`).
- Full field spec, error codes and migration notes: `plugins/PROTOCOL.md`.
- Health is derived from `heartbeat_timeout_seconds` / `stale_after_seconds`; surfaced on the connections page, `/api/v1/status`, and the `loomind_connections` MCP tool.
- **Do not bypass the protocol by writing `plugin_data` directly** — health counters and `plugin_reports` history will desync.
- When a collector runs on another machine and the service sits behind Cloudflare, POST to `127.0.0.1` from the server host instead of the public origin (WAF returns 403 for agent-originated POSTs).

## 4. Extending Loomind

### Add a New MCP Tool

1. Add or update the business operation in `loomind_bench/db.py` (inside `BEGIN IMMEDIATE` if mutating, calling `self._publish(...)` at commit).
2. Register the `@mcp.tool()` wrapper in `loomind_bench/mcp_server.py` inside `create_mcp_server()`, calling `_require_write()` for mutations and catching `StyleValidationError` to return structured errors.
3. Optionally expose a matching Pydantic schema in `loomind_bench/schemas.py`, REST endpoint in `loomind_bench/server.py`, and `navigator.modelContext.registerTool` entry in `loomind_bench/static/app.js`.

### Add an Instance-Private Custom Page (Recommended for Personal Extensions)

To keep user-specific pages out of the public `loomind_bench/` core package:

1. Place Jinja2 templates extending `"base.html"` under `instance/pages/` and optional overrides under `instance/static/custom.css`.
2. In `instance/site.json`, set `"extra_templates_dir": "pages"`, `"extra_static_dir": "static"`, and declare entries in `"custom_pages"` (`id`, `label`, `route`, `template`, `kv_key`, `page_class`).
3. Store page payloads in `site_kv` under `kv_key`; `server.py` renders them with `{data, md_to_html, page_class}` and mounts `/custom-static/custom.css`.

### Add a Built-In Core Web Page

1. Add a module key to `DEFAULT_MODULES` in `loomind_bench/config.py` and `NAV_SPEC` / `NAV_LOW_SPEC` in `loomind_bench/web_render.py`.
2. Add a Jinja2 template extending `base.html` under `loomind_bench/templates/` (avoid dict `.items` attribute access on dicts that contain an `"items"` key — use `obj['items']`).
3. Add a route in `loomind_bench/server.py` guarded by `_html_guard(request)` and `cfg.module_enabled("<module>")`.

## 5. Modern Web UI & Security Conventions

- **Theme & contrast parity**: `base.html` & `login.html` declare `<meta name="color-scheme" content="dark light">`; `workbench.css` pairs `--on-accent` and `--focus-ring` across dark/light/auto themes so `.btn-primary` and `:focus-visible` outlines remain AA-compliant.
- **Accessibility & keyboard ergonomics**: `.skip-link` jumps to `#main-content`; drawer `#menuBtn` maintains `aria-expanded` & restores focus on close; project tabs implement `role="tablist"` / `role="tab"` / `role="tabpanel"` with `ArrowLeft`/`ArrowRight`/`Home`/`End`; `/` focuses search (`#q`).
- **Non-blocking feedback & destructive safety**: `app.js` never uses `alert()` or `confirm()` — API status uses `#toast-stack` (`aria-live="polite"`) and `data-loomind-release` force unlocks require a two-step inline confirmation (`data-confirm-label` + `.btn-confirming`), setting `aria-busy="true"` during in-flight requests.
- **Typography & motion**: Metric digits use `tabular-nums`, cards enforce `min-width: 0; overflow-wrap: anywhere`, and animations are wrapped with `@media (prefers-reduced-motion: reduce)`.
- **Security & MCP transport**:
  - `security_headers_middleware` emits `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, and `Permissions-Policy`.
  - `CORSMiddleware` exposes `Mcp-Session-Id` and `MCP-Protocol-Version` while keeping `allow_credentials=False` so cookies stay strictly same-origin.
  - `/mcp` uses public `build_mcp_http_app()` (`MCPServer.streamable_http_app`) registered directly on `Route("/mcp", ...)` with `MCPAuthASGIApp` (`OPTIONS` preflight handled without 401, Bearer role/actor `ContextVar` isolation) and `mcp_session_manager.run()` entered in FastAPI `lifespan`.
