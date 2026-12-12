# Install Loomind-Bench — instructions for an AI agent

> **Paste this whole file into any AI agent and say "install this".**
> It is written for an agent to execute, not for a human to read.
> Nothing below assumes you can see the repository yet.

---

You are installing **Loomind-Bench**, a self-hosted workspace where a human and one
or more AI agents share task state. It is a single Python package with an embedded
SQLite database — no Docker, no external DB, no message queue.

Your job ends when the four checks in *§5 Verification* all pass. Do not report
success before that, and do not skip a step you have not verified.

---

## 1. Preflight

```bash
python3 --version     # must be >= 3.11
git --version
```

Stop before doing anything else if:

- **Python is below 3.11.** The package uses `X | None` unions at runtime; 3.10 will
  fail at import. Tell the user they need 3.11+ and how to get it on their OS.
- **`~/Loomind-Bench` already exists.** Ask before touching it.
- **The user already runs a Loomind instance** (`instance/site.json` somewhere). That
  holds real data — install elsewhere, never overwrite.

Windows users: WSL2 is the supported path. Native Windows is untested.

---

## 2. Get the code

```bash
git clone <REPO_URL> ~/Loomind-Bench
cd ~/Loomind-Bench
```

Replace `<REPO_URL>` with the URL the user gave you.

If the user handed you a **local path** instead of a URL, `cd` there and skip the clone.

If you were given neither, ask for one of the two before continuing — do not guess.

---

## 3. Install

```bash
./install.sh          # empty workspace
./install.sh --demo   # four sample projects
```

Use `--demo` for a first install unless the user says otherwise: an empty workspace
looks broken to someone who has never seen it.

The script does: find Python ≥ 3.11 → create `.venv/` → `pip install -e .` →
`loomind init --out instance` (skipped if it already exists) → `loomind doctor`.

If `install.sh` is missing or fails, do it manually:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e .
.venv/bin/python -m loomind_bench init --out instance --demo
.venv/bin/python -m loomind_bench doctor
```

`doctor` must print `Status      : OK`. If it does not, its output names the missing
piece — fix that, do not start the server anyway.

---

## 4. Start the server

```bash
.venv/bin/python -m loomind_bench serve --port 8130
```

Run it in the background or in a separate shell (it blocks). Then verify from another
shell with §5.

For a persistent service, write this unit to `~/.config/systemd/user/loomind.service`,
adjusting the two paths:

```ini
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
```

On macOS, use a `launchd` plist instead; on Windows, WSL2 + systemd.

---

## 5. Verification — all four must pass

```bash
# 1. server up
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8130/healthz
# expect: 200

# 2. page renders
curl -s http://127.0.0.1:8130/ | grep -o '<title>[^<]*</title>'
# expect: a <title> line, not empty

# 3. MCP tools (the Accept header is mandatory)
curl -s -X POST http://127.0.0.1:8130/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' \
  | grep -oE 'loomind_[a-z_]+' | sort -u
# expect exactly these ten:
#   loomind_claim  loomind_connections  loomind_decision  loomind_idea
#   loomind_progress  loomind_project_detail  loomind_release
#   loomind_schedule  loomind_status  loomind_timeline

# 4. client config written (you do this in §6)
```

Seeing **eight** tools (missing `loomind_schedule` / `loomind_project_detail`) means the
checkout is old: `git pull` then `pip install -e .` again.

---

## 6. Connect the MCP client

Read `instance/site.json`:

- `auth.enabled: false` → no auth header needed (localhost default).
- `auth.enabled: true` → use `Authorization: Bearer <auth.write_token>`.

Merge this into the user's MCP config — **merge the key, do not replace the file**:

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

If auth is disabled, omit the `headers` object entirely.

| Client | Where the config lives |
|---|---|
| Claude Desktop | `claude_desktop_config.json` |
| Cursor | `.cursor/mcp.json` |
| Cline | MCP settings panel in the UI |
| Other runners | wherever they read `mcpServers` |

Stdio-only client? Use the bridge instead of the HTTP URL:

```bash
/path/to/Loomind-Bench/.venv/bin/python -m loomind_bench mcp --config instance/site.json
```

---

## 7. When something fails

| Symptom | Cause | Fix |
|---|---|---|
| `ImportError: No module named loomind` | Old revision — entry point pointed at the wrong module | `git pull`, then `pip install -e .` |
| `loomind: command not found` | venv not on `PATH` | Use `.venv/bin/loomind` |
| `address already in use` | Port taken | `ss -lntp \| grep :8130` / `lsof -i :8130`, or use `--port 8131` |
| `tools/list` returns nothing, no error | Missing `Accept` header | Add `Accept: application/json, text/event-stream` |
| Pages load but look empty | Database has no rows | `sqlite3 instance/loomind.db 'select count(*) from projects'` — 0 means empty workspace, not a broken install. Use `--demo` to seed. |
| `doctor` reports DB `exists=False` | `init` never ran | `.venv/bin/python -m loomind_bench init --out instance` |
| pip: `Could not find a suitable TLS CA certificate bundle` | Broken certifi path in a hand-made venv | Recreate the venv, or add `--cert /etc/pki/tls/certs/ca-bundle.crt` (RHEL/CentOS family) |

Do **not** fix a failure by editing files inside `loomind_bench/` — that is source
code. Report the error to the user instead.

---

## 8. Boundaries

- **Never overwrite an existing `instance/`** — it holds user data.
- **No `sudo`.** Everything lives in a project-local `.venv`.
- **Do not bind `0.0.0.0`** unless the user explicitly wants network exposure. If they
  do, tell them auth must be enabled first (`auth.enabled: true` plus two tokens) and
  the host should sit behind a TLS-terminating reverse proxy.
- **Do not run collectors** (`plugins/git-tracker`, `plugins/usage-tracker`) unless
  asked — they read the user's filesystem and agent logs.
- **Do not invent data.** An empty workspace is a valid end state. Filling it with
  placeholder projects to make the UI look busy is not.

---

## 9. Report back

Answer in the user's language, short and factual:

```
Installed at   ~/Loomind-Bench   (Python 3.x, venv at .venv)
Database       instance/loomind.db   (demo: 4 projects / 2 decisions)
Server         http://127.0.0.1:8130   — healthz 200
MCP            10 tools verified via tools/list
Client config  <path you wrote, merged into existing mcpServers>
Next           <one sentence: what to open or try first>
```

If a step failed, **lead with the failure**, then list what did work. Never present a
partial install as complete.

---

## What the user gets

Ten pages (overview, projects, ideas, calendar, activity, usage, finance, letters,
connections, settings) and ten MCP tools an agent can call:

| Tool | What it does |
|---|---|
| `loomind_status` | Focus / available / claimed / blocked, one call |
| `loomind_claim` / `loomind_release` | 30-minute lease on a project |
| `loomind_progress` | Record verified progress, optionally release |
| `loomind_timeline` | Recent events for one project |
| `loomind_idea` / `loomind_decision` | Capture an idea / an open question |
| `loomind_connections` | Collector health and freshness |
| `loomind_schedule` | Dated commitments |
| `loomind_project_detail` | Module lists, issues, references |

More detail: `INSTALL.md` (human-facing), `README.md` (what it is for),
`plugins/PROTOCOL.md` (write your own collector).
