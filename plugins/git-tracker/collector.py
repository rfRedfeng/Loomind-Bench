#!/usr/bin/env python3
"""Standalone parameter-free Git tracker plugin (local & SSH) for Loomind."""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _run_cmd(args: List[str], timeout: int = 25) -> Tuple[Optional[int], str, str]:
    try:
        res = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            text=True,
            errors="replace",
        )
        return res.returncode, (res.stdout or "").strip(), (res.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return None, "", "timeout"
    except Exception as exc:
        return None, "", str(exc)


def _git_exec(repo_cfg: Dict[str, Any], git_args: List[str]) -> Tuple[Optional[int], str, str]:
    mode = (repo_cfg.get("mode") or "local").strip().lower()
    repo_path = str(repo_cfg.get("path") or "")
    if mode == "ssh":
        host = str(repo_cfg.get("ssh_host") or "")
        user = str(repo_cfg.get("ssh_user") or "")
        port = int(repo_cfg.get("ssh_port") or 22)
        target = ("%s@%s" % (user, host)) if user else host
        remote_cmd = "git -C %s %s" % (
            shlex.quote(repo_path),
            " ".join(shlex.quote(a) for a in git_args),
        )
        return _run_cmd(["ssh", "-p", str(port), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", target, remote_cmd])
    return _run_cmd(["git", "-C", repo_path] + git_args)


def collect_repo(repo_cfg: Dict[str, Any]) -> Dict[str, Any]:
    slug = str(repo_cfg.get("slug") or "")
    mode = (repo_cfg.get("mode") or "local").strip().lower()
    repo_path = str(repo_cfg.get("path") or "")
    vis = str(repo_cfg.get("visibility") or "public")
    internal = vis == "internal"

    if mode == "local" and not Path(repo_path).expanduser().exists():
        return {"slug": slug, "exists": False, "is_repo": False, "visibility": vis, "error": "path not found"}

    rc_head, head_out, head_err = _git_exec(repo_cfg, ["rev-parse", "HEAD"])
    if rc_head != 0:
        return {
            "slug": slug,
            "exists": mode != "local" or Path(repo_path).expanduser().exists(),
            "is_repo": False,
            "visibility": vis,
            "error": head_err or "not a git repository",
        }

    _, branch, _ = _git_exec(repo_cfg, ["rev-parse", "--abbrev-ref", "HEAD"])
    _, remote, _ = _git_exec(repo_cfg, ["remote", "get-url", "origin"])
    _, st_out, _ = _git_exec(repo_cfg, ["status", "--porcelain=v2", "--branch", "-uno"])
    _, n30_out, _ = _git_exec(repo_cfg, ["rev-list", "--count", "--since=30.days", "HEAD"])
    _, log_out, _ = _git_exec(repo_cfg, ["log", "-12", "--pretty=format:%h|%ad|%ct|%s", "--date=short"])

    dirty = 0
    ahead: Optional[int] = None
    behind: Optional[int] = None
    for line in (st_out or "").splitlines():
        if line.startswith("# branch.ab "):
            for tok in line[12:].split():
                if tok.startswith("+") and tok[1:].isdigit():
                    ahead = int(tok[1:])
                elif tok.startswith("-") and tok[1:].isdigit():
                    behind = int(tok[1:])
        elif line[:2] in ("1 ", "2 ", "u "):
            dirty += 1

    commits: List[Dict[str, Any]] = []
    for line in (log_out or "").splitlines():
        parts = line.split("|", 3)
        if len(parts) != 4:
            continue
        ch, cd, cts, cs = parts
        ts_val = int(cts) if cts.isdigit() else 0
        at_str = datetime.fromtimestamp(ts_val).astimezone().strftime("%H:%M") if ts_val else ""
        commits.append(
            {
                "h": "" if internal else ch,
                "d": cd,
                "at": at_str,
                "ts": ts_val,
                "s": "内部项目提交（细节不公开）" if internal else cs,
            }
        )

    return {
        "slug": slug,
        "exists": True,
        "is_repo": True,
        "visibility": vis,
        "remote": None if internal else (remote or None),
        "branch": None if internal else (branch or None),
        "ahead": None if internal else ahead,
        "behind": None if internal else behind,
        "dirty": dirty,
        "commits_30d": int(n30_out) if n30_out.isdigit() else None,
        "last_date": commits[0]["d"] if commits else None,
        "last_commit": commits[0]["s"] if commits else None,
        "commits": commits,
        "head": "" if internal else head_out[:12],
    }


def push_ingest(server_url: str, token: str, plugin_id: str, payload: Dict[str, Any], status: str = "ok", error: str = "") -> None:
    url = server_url.rstrip("/") + "/api/v1/ingest/" + plugin_id
    body = json.dumps({"status": status, "error": error, "payload": payload}, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        if resp.status >= 400:
            raise RuntimeError("Ingest failed with HTTP %d" % resp.status)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Loomind git-tracker plugin")
    parser.add_argument("--config", required=True, help="Path to plugin config JSON")
    parser.add_argument("--dry-run", action="store_true", help="Print payload JSON without posting")
    args = parser.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    projects_out: Dict[str, Any] = {}
    errors: List[str] = []
    for repo in cfg.get("repos") or []:
        slug = str(repo.get("slug") or "")
        if not slug:
            continue
        blk = collect_repo(repo)
        projects_out[slug] = blk
        if blk.get("error"):
            errors.append("%s: %s" % (slug, blk["error"]))

    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "projects": projects_out,
    }
    if args.dry_run:
        print(json.dumps({"status": "ok" if not errors else "partial", "error": "; ".join(errors), "payload": payload}, ensure_ascii=False, indent=2))
        return 0

    token_env = cfg.get("token_env") or "LOOMIND_WRITE_TOKEN"
    token = os.environ.get(token_env, "")
    push_ingest(
        cfg.get("server_url") or "http://127.0.0.1:8130",
        token,
        "git-tracker",
        payload,
        status="ok" if not errors else "partial",
        error="; ".join(errors),
    )
    print("Ingested %d repository snapshots." % len(projects_out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
