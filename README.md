# Loomind-Bench

**A shared workbench where humans and AI agents pick up work, claim it, and track it.**

No chat logs. No "who is doing what" ambiguity. Just the state of work, readable and writable by both sides.

[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![MCP](https://img.shields.io/badge/MCP-2.0%20%7C%201.x%20compat-6E56CF)](https://modelcontextprotocol.io/)
[![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![WebMCP](https://img.shields.io/badge/WebMCP-experimental-orange)](https://webmachinelearning.github.io/webmcp/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[中文说明](README.zh-CN.md)

---

## Why

When several agents and one human work on the same projects, three things break:

| Problem | Without Loomind-Bench | With it |
|---|---|---|
| Two agents pick the same task | Duplicate work or silent overwrite | Atomic claim with a 30-minute lease that auto-expires |
| Project state lives in chat logs | Must re-read everything each session | One `loomind_status` call returns focus / available / claimed / blocked |
| Finished work goes unnoticed | Someone has to forward it | Writing progress emits a timeline event |
| Ideas sink into conversations | Lost | Structured records with type and stage |
| Decisions stall | Discussed forever | Explicit open questions with options and evidence |

It stores **conclusions, not conversations**: what state a project is in, what the next step is, what is waiting on a decision.

---

## Features

### 1. Seven MCP tools

| Tool | Purpose |
|---|---|
| `loomind_status` | Focus project, available, claimed (who / how long), blocked |
| `loomind_claim` | Atomically claim a project (TTL lease) |
| `loomind_release` | Release a claim |
| `loomind_progress` | Record progress → updates `doing` + appends a timeline event |
| `loomind_timeline` | What happened to a project in the last N days |
| `loomind_idea` | Record an idea with type and stage in one call |
| `loomind_decision` | Register an open decision with options and evidence |

Plus two MCP resources: `loomind://now` and `loomind://llms.txt`.

Works over **Streamable HTTP** (`/mcp`) and **stdio** (`python -m loomind_bench mcp`).

### 2. Web workbench

12 server-rendered pages — zero build step, no bundler, no `node_modules`.

- Live updates via SSE (`/api/v1/stream`)
- Dark / light / auto themes with WCAG contrast checks
- Keyboard navigation, skip-to-content, non-blocking toasts
- Token auth (read token / write token) with cookie sessions

### 3. HTTP API

```
Read:   GET  /api/v1/status   /api/v1/timeline   /api/v1/stream
Write:  POST /api/v1/claim    /release  /progress  /ideas  /decisions
Machine entry points:  /now.json   /llms.txt
Plugin ingest:         POST /api/v1/ingest/{plugin_id}
```

### 4. WebMCP (experimental)

The same actions are registered in-page with `modelContext.registerTool`, so a **browser agent** can drive the workbench. CLI agents use `/mcp`; browser agents use the page. Both go through the same `/api/v1` surface.

> Mounting point is `document.modelContext` per the W3C draft — the current code still references the legacy `navigator.modelContext`, so registration silently no-ops until fixed.

---

## Quick start

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"

# Seed a demo instance (4 projects, 2 decisions, 2 ideas)
.venv/bin/python -m loomind_bench init --demo

# Health check
.venv/bin/python -m loomind_bench doctor

# Serve Web + MCP
.venv/bin/python -m loomind_bench serve --port 8123
```

Or with plain pip:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
python -m loomind_bench init --demo
python -m loomind_bench serve --port 8123
```

### CLI

```bash
python -m loomind_bench init --demo      # initialize an instance + demo data
python -m loomind_bench seed --file X    # import from a JSON seed
python -m loomind_bench serve            # FastAPI + MCP over HTTP
python -m loomind_bench mcp              # MCP over stdio
python -m loomind_bench doctor           # config + database health
python -m loomind_bench export-oss       # export a clean, parameter-free tree
```

---

## Architecture

```
loomind_bench/            13 modules, ~3.5k lines
├── db.py          1173   SQLite WAL, atomic leases (BEGIN IMMEDIATE)
├── server.py       642   FastAPI routes + template rendering
├── web_render.py   447   page composition
├── mcp_server.py   270   MCP 2.0 (MCPServer) + 1.x fallback
├── cli.py          191   init / seed / serve / mcp / doctor / export-oss
├── config.py       170   site config
├── seed.py         166   demo + seed import
├── auth.py         156   tokens, cookies, CSRF, role context
├── validator.py    124   writing-style validation on ingest
├── events.py        70   SSE event bus
├── schemas.py       53   Pydantic request bodies
└── templates/       12 Jinja2 templates
    static/          3 files

plugins/              standalone, parameter-free collectors
├── git-tracker         repo status and commits
├── usage-tracker       ccusage token accounting
└── optional/
    ├── artifact-ci     firmware / build artifacts
    └── markdown-notes  markdown notes from a directory

skills/               agent-facing operating manuals
├── loomind-content-ops   conversation → records (style rules, length caps)
├── loomind-dev-spec      architecture contract for code changes
└── loomind-setup         install, register MCP, schedule jobs
```

**Data isolation**: everything mutable lives in `instance/` — `site.json`, the SQLite file, custom templates and styles. It is gitignored. The core package ships with zero user paths, credentials, or personal domains.

**One dependency tree**: `fastapi`, `uvicorn`, `jinja2`, `mcp`. Storage is a single SQLite file. No external services.

---

## Writing rules (enforced on ingest)

Records are written in a **third-person-free, objective workbench voice**. Chat paraphrases like "he said", "he asked me to" are rejected in favor of engineering phrases.

| ❌ | ✅ |
|---|---|
| he said the data layer comes first | data layer first |
| he asked to batch the OTA | OTA batching pending |

Length caps: `doing` ≤ 35 chars, `next` ≤ 3 steps, `decision question` ≤ 25 chars, `action` ≤ 25 chars. No completion percentages. A commit is not a completion.

---

## Status

| Item | State |
|---|---|
| Local run | ✅ `init --demo` → `doctor` → `serve` all pass |
| Storage | ✅ SQLite WAL with atomic leases |
| MCP 2.0 | ✅ `/mcp` requires Bearer; 2.x primary, 1.x fallback kept |
| WebMCP | ⚠️ mount point needs `document.modelContext` |
| Packaging | ✅ package renamed to `loomind_bench` |
| License | MIT |

---

## License

MIT — see [LICENSE](LICENSE).
