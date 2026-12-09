# Installation

Loomind-Bench is a single Python package. It needs no database server, no message
queue and no container runtime — SQLite is embedded.

---

## Requirements

| | |
|---|---|
| Python | **3.11 or newer** |
| Disk | ~30 MB for the package, plus database growth |
| OS | Linux, macOS, WSL2 (Windows native is untested) |

Everything else (FastAPI, uvicorn, pydantic, MCP, Babel) is installed by pip.
The wheel includes the built web app, built-in pages, themes and the canonical
standard-component manifest; an installed server does not need the repository's
`web/src` directory.

> **Python 3.10 or older will not work.** The code uses `X | None` typing and
> PEP 604 unions at runtime.

---

## Quick start

```bash
git clone https://github.com/<your-org>/Loomind-Bench.git
cd Loomind-Bench
./install.sh --demo
```

`--demo` seeds four sample projects so you can see the interface immediately.
Drop it for an empty workspace.

Then start the server:

```bash
.venv/bin/python -m loomind_bench serve --port 8130
```

Open <http://127.0.0.1:8130>.

### What the script does

1. Finds a Python ≥ 3.11 interpreter.
2. Creates `.venv/` in the repository.
3. `pip install -e .` (editable, so `git pull` updates the running code).
4. Runs `loomind init --out instance` — **skipped if `instance/site.json` already exists**.
5. Runs `loomind doctor` and prints the health summary.

### Installer flags

| Flag | Effect |
|---|---|
| `--demo` | Seed sample projects on first install |
| `--start` | Start the server when installation finishes |
| `--port N` | Port used by `--start` and shown in the next-steps banner |

---

## Manual installation

If you prefer not to run the script:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
python -m loomind_bench init --out instance      # add --demo for sample data
python -m loomind_bench doctor
python -m loomind_bench serve --port 8130
```

The CLI is also installed as `loomind`:

```bash
loomind doctor
loomind serve --port 8130
```

---

## What `init` creates

```
instance/
├── site.json      # configuration (port, title, auth, module toggles)
└── loomind.db     # SQLite database, created on first run
```

Defaults:

| Key | Default | Meaning |
|---|---|---|
| `host` / `port` | `127.0.0.1` / `8130` | Bind address — localhost only |
| `auth.enabled` | `false` | No login required |
| `claim_ttl_minutes` | `30` | Lease lifetime for agent claims |
| `modules` | most `true` | Turn pages off by setting `false` |

**`init` never overwrites an existing `site.json`.** Pass `--force` explicitly if
you really want to reset it.

---

## Running as a service

A minimal systemd user unit:

```ini
# ~/.config/systemd/user/loomind.service
[Unit]
Description=Loomind-Bench workspace

[Service]
WorkingDirectory=/path/to/Loomind-Bench
ExecStart=/path/to/Loomind-Bench/.venv/bin/python -m loomind_bench serve --port 8130
Restart=always

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now loomind
systemctl --user status loomind
```

Logs: `journalctl --user -u loomind -f`.

---

## Connecting an AI agent (MCP)

Loomind-Bench speaks **MCP over streamable HTTP**. Any client that supports a
remote MCP server with a bearer token can connect.

```
Endpoint : http://127.0.0.1:8130/mcp
Transport: streamable HTTP
Auth     : Authorization: Bearer <write_token>   (only when auth.enabled = true)
```

Ten tools are exposed:

| Tool | Purpose |
|---|---|
| `loomind_status` | Focus / available / claimed / blocked |
| `loomind_claim` / `loomind_release` | Acquire or drop a 30-minute lease |
| `loomind_progress` | Record verified progress, optionally release |
| `loomind_timeline` | Recent events for one project |
| `loomind_idea` / `loomind_decision` | Capture an idea / an open question |
| `loomind_connections` | Collector health and freshness |
| `loomind_schedule` | Dated commitments |
| `loomind_project_detail` | Module lists, issues, references |

Resources: `loomind://now`, `loomind://llms.txt`.

### Generic client config

Most MCP clients accept a JSON block shaped like this:

```json
{
  "mcpServers": {
    "loomind": {
      "type": "http",
      "url": "http://127.0.0.1:8130/mcp",
      "headers": { "Authorization": "Bearer <write_token>" }
    }
  }
}
```

Place it wherever your client reads MCP servers from (for Claude Desktop that is
`claude_desktop_config.json`; for Cursor, `.cursor/mcp.json`; for Cline, the MCP
settings panel). The `type`/`url`/`headers` keys are the de-facto convention —
check your client's docs if it differs.

### Verifying the connection

```bash
curl -s -X POST http://127.0.0.1:8130/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

A `result.tools` array with ten entries means the server is reachable.

### stdio instead of HTTP

If your client only supports stdio servers, run the bridge locally:

```bash
python -m loomind_bench mcp --config instance/site.json
```

---

## Enabling authentication

By default the server binds to `127.0.0.1` with auth disabled — fine for a laptop.

**Before exposing it to a network, turn auth on:**

```json
"auth": {
  "enabled": true,
  "user_token": "<browser login token>",
  "read_token": "<AI read token>",
  "write_token": "<AI write token>",
  "cookie_name": "loomind_k"
}
```

Generate a different value for each token with:

```bash
python3 -c "import secrets;print(secrets.token_urlsafe(24))"
```

- `user_token` signs in to the browser with full workspace permissions. Use `LOOMIND_USER_TOKEN` to configure it through the service environment.
- `read_token` grants AI clients read access to the REST and MCP interfaces.
- `write_token` also lets AI clients make changes through those interfaces.

Open `http://127.0.0.1:8130/` and enter the user token once. The browser session lasts up to one year and renews on page entry during its last 30 days. Signing out clears the current browser session. Changing the user token invalidates existing browser sessions.

When upgrading an authenticated instance, add `auth.user_token` before restarting the service. Sign in again after the upgrade. AI clients can continue using their existing Bearer tokens.

Also set `host` to `0.0.0.0` **only** behind a reverse proxy that terminates TLS,
and list the hostnames you serve in `allowed_hosts`.

---

### Scoped Agent credentials

Keep `read_token` / `write_token` only for existing clients that require full-workspace access. Independent Agents can instead use separate credentials under `auth.agents`:

```json
"agents": {
  "organizer": {
    "token": "<unique Agent token>",
    "role": "write",
    "resources": ["actions", "ideas"]
  }
}
```

Each ID maps to a stable `agent:<id>` identity. Credentials must be distinct from browser, legacy and collector tokens. Scoped Agents use `/api/v1/data`, `/api/v1/context`, `loomind_data` and the compact `loomind://context`; legacy whole-workspace pages, maintenance, status and SSE endpoints reject these credentials. Display labels never grant permissions. Remove a credential to revoke it; restart after changing the configuration file. Decision confirmation remains a trusted browser/local-administrator action; Agent-provided confirmation text is only evidence, not approval.

## Optional: data collectors

The workspace core never talks to your filesystem or your AI tools directly.
Anything external — git state, token usage, CI results — arrives through a
**collector**, a small script that POSTs a JSON snapshot.

```
POST /api/v1/plugins/{plugin_id}/register     idempotent
POST /api/v1/ingest/{plugin_id}               snapshot; deduped by report_id
```

Start from `plugins/collector_sdk.py` (stdlib only, copy it anywhere) and read
`plugins/PROTOCOL.md` for the wire format. Ready-made collectors live in
`plugins/git-tracker/` and `plugins/usage-tracker/`.

Without collectors the workspace works fine — the *Usage* and *Connections* pages
simply stay empty.

---

## Troubleshooting

**`loomind: command not found`**
The script installs into `.venv/`, which is not on your `PATH`. Use
`.venv/bin/loomind` or activate the venv first.

**`ImportError: No module named loomind`**
You are on an older revision where `pyproject.toml` pointed the entry point at the
wrong module. Pull the latest `main`, or run `pip install -e .` again.

**`address already in use`**
Another process holds the port. Find it with `ss -lntp | grep :8130` (Linux) or
`lsof -i :8130` (macOS), then stop it or pass `--port` with a different value.

**Page loads but everything is empty**
Check `instance/loomind.db` exists and has rows: `sqlite3 instance/loomind.db
'select count(*) from projects'`. If the DB is empty the server is fine and the
workspace simply has no data yet.

**MCP client connects but no tools appear**
Confirm `Accept: application/json, text/event-stream` is sent — MCP streamable
HTTP rejects requests without it. Also verify the token matches
`auth.write_token`, not `auth.read_token`.

**Static assets 404 after an upgrade**
Template and static files ship inside the package. Re-run `pip install -e .` so the
new files are picked up.

---

## Uninstall

```bash
rm -rf .venv instance
```

`instance/` holds all your data. Copy it somewhere first if you want to keep it —
you can restore it into a fresh install of the same version.

---

## Next steps

- `README.md` — what the workspace is for and the five data types.
- `plugins/PROTOCOL.md` — write your own collector.
- `skills/` — three skills that teach an AI agent how to use the workspace.
- `docs/` — architecture notes.
