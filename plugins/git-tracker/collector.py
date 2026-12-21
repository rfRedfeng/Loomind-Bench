#!/usr/bin/env python3
"""Standalone parameter-free Git tracker plugin (local & SSH) for Loomind."""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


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


def _today_metric(status: str, reason: str, *, timezone_name: str, date_str: Optional[str], branch: Optional[str], value: Optional[int] = None) -> Dict[str, Any]:
    return {
        "status": status,
        "reason": reason,
        "value": value,
        "unit": "commits",
        "time_window": "today",
        "timezone": timezone_name,
        "date": date_str,
        "branch": branch,
        "commit_time": "committer",
        "reachable_scope": "branch",
    }


def _resolve_tz(repo_cfg: Dict[str, Any], default_timezone: Optional[str]) -> Tuple[Optional[Any], str, Optional[str], int, int]:
    tz_name = str(repo_cfg.get("timezone") or default_timezone or "UTC").strip() or "UTC"
    now_dt = repo_cfg.get("_now") if isinstance(repo_cfg.get("_now"), datetime) else None
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    elif now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return None, tz_name, now_dt.astimezone(timezone.utc).date().isoformat(), 0, 0
    local_now = now_dt.astimezone(tz)
    start_dt = datetime.combine(local_now.date(), datetime.min.time(), tzinfo=tz)
    end_dt = start_dt + timedelta(days=1)
    return tz, tz_name, local_now.date().isoformat(), int(start_dt.timestamp()), int(end_dt.timestamp())


def _count_today_commits(
    repo_cfg: Dict[str, Any],
    default_timezone: Optional[str],
    branch_hint: Optional[str] = None,
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    repo_for_tz = dict(repo_cfg)
    if now is not None:
        repo_for_tz["_now"] = now
    tz, tz_name, date_str, start_epoch, end_epoch = _resolve_tz(repo_for_tz, default_timezone)
    configured_branch = str(repo_cfg.get("branch") or "").strip()
    if tz is None:
        return _today_metric("data_unavailable", "invalid_timezone", timezone_name=tz_name, date_str=date_str, branch=configured_branch or branch_hint)
    if configured_branch:
        rc_ref, _out, _err = _git_exec(repo_cfg, ["rev-parse", "--verify", configured_branch + "^{commit}"])
        if rc_ref != 0:
            return _today_metric("data_unavailable", "no_branch", timezone_name=tz_name, date_str=date_str, branch=configured_branch)
        ref = configured_branch
        branch_name = configured_branch
    else:
        ref = branch_hint or "HEAD"
        branch_name = branch_hint or "HEAD"
    rc_log, log_out, _log_err = _git_exec(repo_cfg, ["log", "--format=%ct", ref, "--"])
    if rc_log != 0:
        return _today_metric("data_unavailable", "commit_log_failed", timezone_name=tz_name, date_str=date_str, branch=branch_name)
    count = 0
    for line in (log_out or "").splitlines():
        token = line.strip()
        if not token.lstrip("-").isdigit():
            continue
        ts = int(token)
        if start_epoch <= ts < end_epoch:
            count += 1
    return _today_metric("ready", "ok", timezone_name=tz_name, date_str=date_str, branch=branch_name, value=count)


def collect_repo(
    repo_cfg: Dict[str, Any],
    *,
    default_timezone: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    slug = str(repo_cfg.get("slug") or "")
    mode = (repo_cfg.get("mode") or "local").strip().lower()
    repo_path = str(repo_cfg.get("path") or "")
    vis = str(repo_cfg.get("visibility") or "public")
    internal = vis == "internal"

    if mode == "local" and not Path(repo_path).expanduser().exists():
        return {
            "slug": slug, "exists": False, "is_repo": False, "visibility": vis, "error": "path not found",
            "commits_today": _today_metric("data_unavailable", "repo_unavailable", timezone_name=str(repo_cfg.get("timezone") or default_timezone or "UTC"), date_str=None, branch=repo_cfg.get("branch")),
        }

    rc_head, head_out, head_err = _git_exec(repo_cfg, ["rev-parse", "HEAD"])
    if rc_head != 0:
        rc_repo, repo_out, _ = _git_exec(repo_cfg, ["rev-parse", "--is-inside-work-tree"])
        reason = "empty_repository" if rc_repo == 0 and repo_out.strip() == "true" else "not_a_repository"
        tz_name = str(repo_cfg.get("timezone") or default_timezone or "UTC")
        today_metric = _count_today_commits(repo_cfg, default_timezone, None, now=now)
        today_metric.update({"status": "data_unavailable", "reason": reason, "value": None})
        return {
            "slug": slug,
            "exists": mode != "local" or Path(repo_path).expanduser().exists(),
            "is_repo": False,
            "visibility": vis,
            "commits_today": today_metric,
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

    branch_hint = branch if rc_branch == 0 and branch else None
    metric = _count_today_commits(repo_cfg, default_timezone, branch_hint, now=now)
    if metric.get("status") != "ready" and "today count failed" not in errors:
        errors.append("today count failed")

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
        "commits_today": metric,
        "head": "" if internal else head_out[:12],
        **({"error": "; ".join(errors)} if errors else {}),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Loomind git-tracker plugin")
    parser.add_argument("--config", required=True, help="Path to plugin config JSON")
    parser.add_argument("--dry-run", action="store_true", help="Print payload JSON without posting")
    args = parser.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    default_tz = cfg.get("timezone")
    projects_out: Dict[str, Any] = {}
    errors: List[str] = []
    for repo in cfg.get("repos") or []:
        slug = str(repo.get("slug") or "")
        if not slug:
            continue
        blk = collect_repo(repo, default_timezone=default_tz)
        projects_out[slug] = blk
        if blk.get("error"):
            errors.append("%s: %s" % (slug, blk["error"]))

    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        **({"timezone": default_tz} if default_tz else {}),
        "projects": projects_out,
    }
    if not projects_out:
        errors.append("No repositories configured")
    valid = sum(1 for block in projects_out.values() if block.get("is_repo") and not block.get("error"))
    status = "failed" if not valid else ("partial" if errors else "ok")
    return deliver(cfg, "git-tracker", build_report(payload, status, "; ".join(errors)), args.dry_run, count=valid)


if __name__ == "__main__":
    raise SystemExit(main())
