#!/usr/bin/env python3
"""Standalone parameter-free AI usage & token metrics plugin for Loomind."""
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


def _valid_usage(data: Any) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("totals"), dict):
        return False
    total = data["totals"].get("totalTokens")
    return isinstance(total, (int, float)) and total >= 0


def _run_json_command(command: str, ssh_host: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    if ssh_host:
        host = str(ssh_host.get("host") or "")
        user = str(ssh_host.get("user") or "")
        port = int(ssh_host.get("port") or 22)
        target = ("%s@%s" % (user, host)) if user else host
        args = ["ssh", "-p", str(port), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", target, command]
    else:
        args = ["bash", "-lc", command]
    try:
        res = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180, text=True, errors="replace")
    except Exception:
        return None
    out = (res.stdout or "").strip()
    if res.returncode != 0 or "{" not in out:
        return None
    try:
        data = json.loads(out[out.index("{") :])
    except Exception:
        return None
    if not _valid_usage(data):
        return None
    return data


def _fetch_source(src_cfg: Dict[str, Any], ssh_host: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    cmd = str(src_cfg.get("command") or "").strip()
    json_file = str(src_cfg.get("json_file") or "").strip()
    if json_file and not ssh_host:
        p = Path(json_file).expanduser()
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if not _valid_usage(data):
                    return None
                data["_collector_file_at"] = datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec="seconds")
                return data
            except Exception:
                return None
    if json_file and ssh_host and not cmd:
        cmd = "cat %s" % shlex.quote(json_file)
    if not cmd:
        return None
    return _run_json_command(cmd, ssh_host=ssh_host)


def aggregate_usage(cfg: Dict[str, Any], raw_samples: Optional[List[Tuple[str, str, Dict[str, Any]]]] = None) -> Dict[str, Any]:
    sources_cfg = cfg.get("sources") or []
    ssh_hosts = cfg.get("remote_ssh_hosts") or []
    cmd_template = str(cfg.get("command_template") or "").strip()

    errors: List[str] = []
    samples: List[Tuple[str, str, Dict[str, Any]]] = list(raw_samples or [])
    if raw_samples is None:
        for entry in sources_cfg:
            if isinstance(entry, dict):
                key = str(entry.get("key") or "").strip()
                label = str(entry.get("name") or key)
                src_cfg = dict(entry)
            elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
                key, label = str(entry[0]), str(entry[1])
                src_cfg = {"key": key, "name": label}
            else:
                continue
            if not key:
                continue
            if not src_cfg.get("command") and cmd_template:
                src_cfg["command"] = cmd_template.format(key=shlex.quote(key))

            got = _fetch_source(src_cfg)
            if got:
                samples.append((key, label, got))
            else:
                errors.append("%s: missing or invalid usage data" % key)
            for host_cfg in ssh_hosts:
                remote_got = _fetch_source(src_cfg, ssh_host=host_cfg)
                if remote_got:
                    rkey = "%s-%s" % (key, host_cfg.get("tag") or "remote")
                    rlabel = "%s (%s)" % (label, host_cfg.get("tag") or host_cfg.get("host") or "remote")
                    samples.append((rkey, rlabel, remote_got))
                else:
                    errors.append("%s (%s): missing or invalid usage data" % (key, host_cfg.get("tag") or "remote"))

    agents: List[Dict[str, Any]] = []
    days: Dict[str, Dict[str, Any]] = {}
    day_cost: Dict[str, float] = {}
    models_agg: Dict[str, Dict[str, Any]] = {}
    agent_models: List[Dict[str, Any]] = []

    for key, label, data in samples:
        totals = data.get("totals") or {}
        daily = data.get("daily") or []
        per_agent_models: Dict[str, Dict[str, Any]] = {}
        agents.append(
            {
                "key": key,
                "name": label,
                "tokens": int(totals.get("totalTokens") or 0),
                "input": int(totals.get("inputTokens") or 0),
                "output": int(totals.get("outputTokens") or 0),
                "cache": int(totals.get("cacheReadTokens") or 0) + int(totals.get("cacheCreationTokens") or 0),
                "cost": round(float(totals.get("totalCost") or totals.get("costUSD") or 0), 2),
                "days": len(daily),
            }
        )
        for row in daily:
            d = row.get("date")
            if not d:
                continue
            tok = int(row.get("totalTokens") or 0)
            slot = days.setdefault(d, {"total": 0, "byd": {}})
            slot["total"] += tok
            slot["byd"][key] = slot["byd"].get(key, 0) + tok
            day_cost[d] = round(day_cost.get(d, 0.0) + float(row.get("totalCost") or row.get("costUSD") or 0), 4)

            pairs: List[Tuple[str, int, Optional[float]]] = []
            for mb in row.get("modelBreakdowns") or []:
                pairs.append(
                    (
                        str(mb.get("modelName") or "unknown"),
                        int(mb.get("inputTokens") or 0)
                        + int(mb.get("outputTokens") or 0)
                        + int(mb.get("cacheReadTokens") or 0)
                        + int(mb.get("cacheCreationTokens") or 0),
                        float(mb.get("cost") or 0),
                    )
                )
            if not pairs and isinstance(row.get("models"), dict):
                rc = float(row.get("totalCost") or row.get("costUSD") or 0)
                for mn, mv in row["models"].items():
                    tk = int(mv.get("totalTokens") or 0) or (
                        int(mv.get("inputTokens") or 0)
                        + int(mv.get("outputTokens") or 0)
                        + int(mv.get("cacheReadTokens") or 0)
                        + int(mv.get("cacheCreationTokens") or 0)
                    )
                    pairs.append((str(mn), tk, None))
                tt = sum(p[1] for p in pairs) or 1
                pairs = [(n, tk, rc * tk / tt if c is None else c) for n, tk, c in pairs]

            for mn, tk, cst in pairs:
                cval = float(cst or 0)
                gm = models_agg.setdefault(mn, {"name": mn, "tokens": 0, "cost": 0.0})
                gm["tokens"] += tk
                gm["cost"] = round(gm["cost"] + cval, 4)
                am = per_agent_models.setdefault(mn, {"name": mn, "tokens": 0, "cost": 0.0})
                am["tokens"] += tk
                am["cost"] = round(am["cost"] + cval, 4)

        if per_agent_models:
            agent_models.append(
                {
                    "key": key,
                    "models": sorted(per_agent_models.values(), key=lambda x: -x["tokens"]),
                }
            )

    observed_times = []
    for _, _, sample in samples:
        for candidate in (sample.get("data_at"), sample.get("generated_at"), sample.get("generated"), sample.get("_collector_file_at")):
            try:
                stamp = datetime.fromisoformat(str(candidate))
                if stamp.tzinfo is not None:
                    observed_times.append(stamp)
                    break
            except ValueError:
                pass
    tot_tokens = sum(a["tokens"] for a in agents)
    tot_cost = round(sum(a["cost"] for a in agents), 2)
    return {
        "generated": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
        "data_at": min(observed_times).isoformat() if observed_times else None,
        "pc_status": "failed" if not samples else ("partial" if errors else "ok"),
        "collection_errors": errors or ([] if samples else ["No usage sources collected"]),
        "sources": agents,
        "days": days,
        "day_cost": day_cost,
        "models": sorted(models_agg.values(), key=lambda x: -x["tokens"]),
        "agent_models": agent_models,
        "totals": {"tokens": tot_tokens, "cost": tot_cost},
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Loomind usage-tracker plugin")
    parser.add_argument("--config", required=True, help="Path to plugin config JSON")
    parser.add_argument("--dry-run", action="store_true", help="Print payload JSON without posting")
    args = parser.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    try:
        payload = aggregate_usage(cfg)
        report = build_report(payload, payload["pc_status"], "; ".join(payload["collection_errors"]), data_at=payload["data_at"])
    except Exception as exc:
        payload = {}
        report = build_report({}, "failed", "Usage collection failed: %s" % exc)
    return deliver(cfg, "usage-tracker", report, args.dry_run, count=len(payload.get("sources", [])))



if __name__ == "__main__":
    raise SystemExit(main())
