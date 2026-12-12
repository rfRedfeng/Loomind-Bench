---
name: loomind-setup
description: Install, initialize, run, verify, and configure MCP 2.0 (2026-07-28 + backward-compatible 2025-11-25) and optional plugins/cron for a Loomind workspace from scratch.
---

# Loomind v2 Setup Guide (Zero Assumptions)

Follow these steps in order when setting up Loomind on a new machine or agent environment. Do not assume any service, token, or database already exists.

## 1. Install Dependencies in Isolated `.venv`

Ensure **Python >= 3.11** is available (`mcp>=2.0.0` requires Python >= 3.11). Use a project-local `.venv` via `uv` so global tools are unaffected:

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

Verify CLI entrypoint and MCP SDK version (`2.x` + protocol `2026-07-28`):

```bash
.venv/bin/python -m loomind_bench --help
.venv/bin/python -c "import importlib.metadata as md, mcp.types as mt; print('mcp:', md.version('mcp'), 'proto:', mt.LATEST_PROTOCOL_VERSION)"
```

## 2. Initialize Instance & Database

Choose **either** a fresh demo workspace **or** seed from your own JSON file:

```bash
# Option A: Fresh open-source demo workspace
.venv/bin/python -m loomind_bench init --demo --out instance

# Option B: Initialize empty config and import from a custom seed JSON file
.venv/bin/python -m loomind_bench init --out instance
.venv/bin/python -m loomind_bench seed --file /path/to/seed.json --config instance/site.json
```

Customize `instance/site.json` (`site_title`, `owner`, `base_url`, `modules`, `project_aliases`, `redact_rules`). Keep `instance/` and `.venv/` out of version control.

### Configure Auth Tokens (Recommended for Network Exposure)

Edit `instance/site.json` (`auth.enabled: true`, `read_token`, `write_token`) or export environment variables:

```bash
export LOOMIND_AUTH_ENABLED=true
export LOOMIND_READ_TOKEN="replace-with-read-token"
export LOOMIND_WRITE_TOKEN="replace-with-write-token"
```

## 3. Start the Persistent Web + MCP Service

### Foreground test run

```bash
.venv/bin/python -m loomind_bench serve --config instance/site.json --host 127.0.0.1 --port 8130
```

### Persistent user service (`systemd --user`)

Create `~/.config/systemd/user/loomind.service`:

```ini
[Unit]
Description=Loomind Dynamic Workspace and MCP 2.0 Server
After=network.target

[Service]
Type=simple
WorkingDirectory=/path/to/loomind-repo
Environment=LOOMIND_CONFIG=/path/to/loomind-repo/instance/site.json
ExecStart=/path/to/loomind-repo/.venv/bin/python -m loomind_bench serve
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
```

Enable and start:

```bash
systemctl --user daemon-reload
systemctl --user enable --now loomind
```

### Step 3 Verification

```bash
curl -fsS http://127.0.0.1:8130/healthz
.venv/bin/python -m loomind_bench doctor --config instance/site.json
```

Expected: `{"ok": true, ..., "mcp": {"sdk_version": "2.x", "server_class": "MCPServer", "latest_protocol_version": "2026-07-28", ...}}` and `Status : OK`.

## 4. Register MCP Client

Loomind exposes the exact same 10 tools over **Streamable HTTP** (`/mcp`, supporting both `2026-07-28` stateless modern requests and `2025-11-25` handshake-era clients) and **stdio** (`.venv/bin/python -m loomind_bench mcp`).

The eight tools: `loomind_status`, `loomind_claim`, `loomind_release`, `loomind_progress`, `loomind_timeline`, `loomind_idea`, `loomind_decision`, `loomind_connections` (collector health), `loomind_schedule` (dated commitments), `loomind_project_detail` (module/issue/resource blocks).

### Streamable HTTP (for remote MCP clients / agent runners)

Configure your MCP client with the Streamable HTTP endpoint and Bearer token:

```json
{
  "mcpServers": {
    "loomind": {
      "transport": "streamable-http",
      "url": "http://127.0.0.1:8130/mcp",
      "headers": {
        "Authorization": "Bearer ${LOOMIND_WRITE_TOKEN}"
      }
    }
  }
}
```

### Local stdio (for desktop CLI / IDE agents)

```json
{
  "mcpServers": {
    "loomind": {
      "command": "/path/to/loomind-repo/.venv/bin/python",
      "args": ["-m", "loomind", "mcp", "--config", "/path/to/loomind-repo/instance/site.json"],
      "env": {
        "LOOMIND_ACTOR": "local-agent"
      }
    }
  }
}
```

### Step 4 Verification (MCP 2.0 Modern Stateless `2026-07-28` Check)

```bash
curl -fsS http://127.0.0.1:8130/mcp \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  -H "MCP-Protocol-Version: 2026-07-28" \
  -H "Mcp-Method: tools/list" \
  -H "Authorization: Bearer $LOOMIND_WRITE_TOKEN" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/list",
    "params": {
      "_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {}
      }
    }
  }'
```

## 5. Optional: Configure Scheduled Digestion (Cron)

Keep responsibilities strictly separated:
- **Skill (`loomind-content-ops`)** defines *how* to filter facts, follow objective style rules, and call MCP tools.
- **Cron** only defines *when* to run, decided by the user.

Example schedule entry (user-configured frequency in your preferred scheduler / cron runner):

```text
Schedule : 17 */2 * * *
Skill    : loomind-content-ops
Prompt   : Follow loomind-content-ops to review today's work logs and record verified progress or ideas via Loomind MCP tools.
```

## 6. Optional: Enable External Plugins

Collectors use the shared stdlib client `plugins/collector_sdk.py`; the wire format is defined in
`plugins/PROTOCOL.md` (register → ingest, `report_id` dedupe, health thresholds).

Copy example configs inside `plugins/git-tracker/` or `plugins/usage-tracker/` to a private path (e.g., `instance/git-tracker.json`), test with `--dry-run`, then schedule:

```bash
python3 plugins/git-tracker/collector.py --config instance/git-tracker.json --dry-run
LOOMIND_WRITE_TOKEN="$LOOMIND_WRITE_TOKEN" python3 plugins/git-tracker/collector.py --config instance/git-tracker.json
```

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `401 Unauthorized` on `/mcp` or `/now.json` | Auth enabled and Bearer token missing/wrong | Pass `Authorization: Bearer <write_token>` (or `read_token` for read-only endpoints) |
| `403 Write permission required` | Connected with `read_token` instead of `write_token` | Switch MCP/plugin token to `write_token` |
| `400 Header mismatch` on `2026-07-28` `/mcp` | Missing `Mcp-Method`, `Mcp-Name`, or `_meta` protocol fields | Send `MCP-Protocol-Version: 2026-07-28`, `Mcp-Method`, `Mcp-Name` (for `tools/call`), and `params._meta`, or omit `MCP-Protocol-Version` for legacy stateless mode |
| `421 Misdirected Request` on `/mcp` behind reverse proxy | `allowed_hosts` configured without proxy domain | Add proxy hostname to `allowed_hosts` in `site.json`, or leave `allowed_hosts: []` behind trusted local tunnel |
| `Address already in use` | Port `8130` already occupied | Change `port` in `site.json` or pass `--port` |
| Database not initialized | `serve` or `doctor` run before `init` / `seed` | Run `.venv/bin/python -m loomind_bench init --demo` or `.venv/bin/python -m loomind_bench seed --file <seed.json>` |
