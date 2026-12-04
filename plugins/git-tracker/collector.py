#!/usr/bin/env python3
"""Standalone parameter-free Git tracker plugin (local & SSH) for Loomind."""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collector_sdk import build_report, deliver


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

    rc_branch, branch, err_branch = _git_exec(repo_cfg, ["rev-parse", "--abbrev-ref", "HEAD"])
    _, remote, _ = _git_exec(repo_cfg, ["remote", "get-url", "origin"])
    rc_status, st_out, err_status = _git_exec(repo_cfg, ["status", "--porcelain=v2", "--branch", "-uno"])
    rc_count, n30_out, err_count = _git_exec(repo_cfg, ["rev-list", "--count", "--since=30.days", "HEAD"])
    rc_log, log_out, err_log = _git_exec(repo_cfg, ["log", "-12", "--pretty=format:%h|%ad|%ct|%s", "--date=short"])

    errors = [err or label for rc, err, label in (
        (rc_branch, err_branch, "branch read failed"), (rc_status, err_status, "status read failed"),
        (rc_count, err_count, "commit count failed"), (rc_log, err_log, "log read failed")) if rc != 0]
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
        **({"error": "; ".join(errors)} if errors else {}),
    }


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
    if not projects_out:
        errors.append("No repositories configured")
    valid = sum(1 for block in projects_out.values() if block.get("is_repo") and not block.get("error"))
    status = "failed" if not valid else ("partial" if errors else "ok")
    return deliver(cfg, "git-tracker", build_report(payload, status, "; ".join(errors)), args.dry_run, count=valid)



if __name__ == "__main__":
    raise SystemExit(main())
