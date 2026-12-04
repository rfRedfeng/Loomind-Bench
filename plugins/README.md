# Loomind Plugins

Loomind core never embeds user-specific repository paths, SSH hosts, or AI CLI log locations. All environment-specific collection lives in isolated plugins that run standalone (cron, systemd timer, or local desktop task) and report snapshots over HTTP.

## Standard Ingest Contract

- **Endpoint**: `POST <server_url>/api/v1/ingest/<plugin_id>`
- **Auth**: `Authorization: Bearer <write_token>` (token value read from env var named in `token_env`, typically `LOOMIND_WRITE_TOKEN`)
- **Body**:
  ```json
  {
    "status": "ok",
    "error": "",
    "payload": { "...": "plugin-specific JSON object" }
  }
  ```

## Available Plugins

1. `git-tracker/` — Collects git branch, dirty count, 30-day commit count, and recent commits from local directories or remote SSH hosts.
2. `usage-tracker/` — Collects AI tool token usage and cost summaries from JSON exports or configurable commands (locally or over SSH).
3. `optional/markdown-notes/` — Reads a markdown notes folder and syncs idea drafts (`"kind": "ideas"`) into Loomind.
4. `optional/artifact-ci/` — Reads configurable version text files and CI JSON reports.

## Testing Safely

Every collector supports `--config <path> --dry-run` to inspect the generated JSON payload without modifying the server or sending network requests.

## Open-Source Policy

Never commit real `config.json` files containing tokens, hostnames, or private paths. Only `config.example.json` templates are tracked in Git.
