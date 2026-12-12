---
name: loomind-content-ops
description: Protocol for reading workspace status, claiming tasks safely, recording objective engineering progress, ideas, and decisions exclusively via Loomind MCP tools.
---

# Loomind Content Ops & Agent Claim Protocol

All workspace mutations MUST go through Loomind MCP tools (`loomind_status`, `loomind_claim`, `loomind_release`, `loomind_progress`, `loomind_timeline`, `loomind_idea`, `loomind_decision`, `loomind_connections`, `loomind_schedule`, `loomind_project_detail`). Never hand-edit legacy JSON snapshots when the Loomind service is active.

## 1. Agent Claim Protocol (Before & After Doing Work)

1. **Read current state first**:
   - Call `loomind_status()`.
   - Inspect `focus`, `available`, `claimed`, and `blocked`.
2. **Pick an eligible task**:
   - Choose a project present in `available`.
   - Respect `claimed`: if a slug is already claimed by another actor, do NOT touch it.
   - Respect `blocked`: items marked `blocking: true` cannot be claimed until resolved.
3. **Claim atomically**:
   - Call `loomind_claim(slug="<slug>", note="<short intent>", by="<your-agent-id>")`.
   - If the response returns `ok: false` (`already_claimed`), immediately call `loomind_status()` again and pick another available item or stop cleanly.
4. **Lease renewal & 30-minute takeover rule**:
   - Claims carry a 30-minute TTL (`expires_in_min`).
   - For longer sessions, re-call `loomind_claim(slug=..., note=..., by="<same-agent-id>")` to renew the lease.
   - If an agent crashes or stops updating for 30 minutes, the lock expires automatically and the project returns to `available` for takeover.
5. **Finish & release**:
   - Record objective verified facts via `loomind_progress(slug=..., text=..., next=..., by="<same-agent-id>", release=True)`.
   - If abandoning work without progress, call `loomind_release(slug=..., by="<same-agent-id>")`.

## 2. Digest-to-Workspace Rules

When summarizing conversation logs or daily digests:
1. Extract only verifiable facts (completed modules, test results, concrete hardware measurements, finalized outlines, or explicit open questions).
2. Ignore idle chatter, unverified guesses, or redundant duplicates.
3. Route each extracted fact to the matching MCP tool:
   - Project status update → `loomind_progress(slug, text, next?)`
   - New concept or draft → `loomind_idea(title, type, stage, body, project?, summary?)`
   - Unresolved choice needing human sign-off → `loomind_decision(question, options, project, evidence, impact, blocking?)`
   - Inspecting recent history before writing → `loomind_timeline(slug, days=7)`
   - Checking whether an external data source is fresh before quoting its numbers → `loomind_connections()`
   - A confirmed date/time commitment → `loomind_schedule(date, title, time?, note?)`
   - Module lists, known issues, reference material, or a rewritten next step → `loomind_project_detail(slug, blocks?, issues?, resources?, next_step?)`

## 2.5 Collector Health (`loomind_connections`)

External sources (`desktop-git`, `legacy-evidence`, `usage-tracker`, …) report through
`POST /api/v1/ingest/{plugin_id}` per `plugins/PROTOCOL.md`.

Before quoting any number that came from a collector, call `loomind_connections()`:

- `status: ok` + fresh `data_at` → safe to quote.
- `stale` / `failed` → say so explicitly; do not present the last snapshot as current.
- `unregistered` source → it exists in the source registry but has never reported.

Never fabricate a number for a source whose health is not `ok`.

## 2.6 Structured Writes (schedule / project detail)

Two surfaces used to be seed-only. Both now accept agent writes:

**`loomind_schedule(date, title, time?, note?, by?)`**

- `date` = `YYYY-MM-DD`, `title` short and concrete, `time` = `HH:MM` when known.
- Same `date` + `title` overwrites instead of duplicating — safe to re-call.
- Only write commitments the user actually stated. Never invent dates from context.

**`loomind_project_detail(slug, blocks?, issues?, resources?, next_step?, by?)`**

- `blocks` is a dict of `{block_name: {kind, body|items}}`; entries merge by key, other blocks are preserved.
- `issues` / `resources` are lists; new entries are prepended.
- `next_step` rewrites the project's next-step string (same 3-step `→` format as `loomind_progress`).
- Use it for module inventories, blocker lists and doc links — not for routine progress (that is `loomind_progress`).

## 3. Strict Objective Style Rules

Loomind validates every write on the server and rejects violations with `reason: "validation_failed"`:
- **Zero-person objective tone**: Never write conversational attribution or pronouns such as `"他让"`, `"他说"`, `"我负责"`, `"等你"`, `"待你"`. State the system/artifact fact directly.
- **`doing` (`text`) limits**: Maximum **140 characters**, and **MUST NOT contain `HH:MM` timestamps** (timestamps are recorded automatically in `events`).
- **`next` formatting**: Up to 3 concrete steps separated by ` → ` (do not use `1)` / `2)` numbering). Maximum 120 characters.
- **`idea` `stage` enum**: Must be one of `想法` / `构思中` / `方案` / `成稿` / `待整理`; `summary` <= 150 characters.
- **`decision`**: `options` must be a non-empty list of concrete choices. Set `blocking: true` ONLY when the open question prevents all further agent work on that project.
- **On `validation_failed`**: Read the returned `errors` list, rewrite the text into clean objective phrasing, and retry the tool call.
