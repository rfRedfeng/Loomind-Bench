# Loomind Plugins

Loomind core never embeds user-specific repository paths, SSH hosts, or AI CLI log locations. All environment-specific collection lives in isolated plugins that run standalone (cron, systemd timer, or local desktop task) and report snapshots over HTTP.

## Standard Collector Protocol v1

The authoritative contract is [PROTOCOL.md](PROTOCOL.md), covering registration, source ownership, snapshots, heartbeats, retries, health states, migration, and troubleshooting.

1. `POST /api/v1/plugins/<plugin_id>/register` registers metadata, timeout/freshness thresholds and source bindings.
2. `POST /api/v1/ingest/<plugin_id>` submits `{schema_version, report_id, collected_at, data_at, status, error, source_results, payload}`.
3. `GET /api/v1/connections` and MCP `loomind_connections` expose collector and source health.
4. `GET /api/v1/plugins/<plugin_id>/reports` exposes the latest 100 reports.

Use Bearer write authentication for registration/ingest and read authentication for queries when site auth is enabled. Bundled collectors share the standard-library `collector_sdk.py` client and automatically register before delivery. Keep this file and the directory structure when copying collectors. Legacy `{status, error, payload}` requests remain accepted, with missing freshness evidence marked unverified.

## Available Plugins

1. `git-tracker/` — Collects git branch, dirty count, 30-day commit count, and recent commits from local directories or remote SSH hosts.
2. `usage-tracker/` — Collects AI tool token usage and cost summaries from JSON exports or configurable commands (locally or over SSH).
3. `optional/markdown-notes/` — Reads a markdown notes folder and syncs idea drafts (`"kind": "ideas"`) into Loomind.
4. `optional/artifact-ci/` — Reads configurable version text files and CI JSON reports.

## Testing Safely

Every collector supports `--config <path> --dry-run` to inspect the generated JSON payload without modifying the server or sending network requests.

## Open-Source Policy

Never commit real `config.json` files containing tokens, hostnames, or private paths. Only `config.example.json` templates are tracked in Git.
