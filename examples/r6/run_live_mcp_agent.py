#!/usr/bin/env python3
"""Drive real HTTP Streamable MCP calls against a running local Loomind-Bench server.

Usage:
    python examples/r6/run_live_mcp_agent.py --probe
    python examples/r6/run_live_mcp_agent.py --step progress
    python examples/r6/run_live_mcp_agent.py --step message
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8136/mcp"


def mcp_call(url: str, method: str, params: dict, req_id: int = 1, token: str = "") -> dict:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        raw = resp.read().decode("utf-8")
    for line in raw.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    return json.loads(raw)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--token", default="")
    ap.add_argument("--probe", action="store_true", help="Run initialize + tools/list probe")
    ap.add_argument("--step", choices=["progress", "message", "inbox"], default="")
    args = ap.parse_args()

    init = mcp_call(args.url, "initialize", {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "live-mcp-demo", "version": "1.0.0"},
    }, req_id=1, token=args.token)
    server_info = (init.get("result") or {}).get("serverInfo") or {}
    proto = (init.get("result") or {}).get("protocolVersion") or "unknown"
    print(f"[MCP OK] {server_info.get('name', 'loomind')} (protocol {proto})")

    if args.probe or not args.step:
        tools = mcp_call(args.url, "tools/list", {}, req_id=2, token=args.token)
        names = [t["name"] for t in ((tools.get("result") or {}).get("tools") or [])]
        print(f"[Tools] {len(names)} available: {', '.join(names)}")
        return

    if args.step == "inbox":
        res = mcp_call(args.url, "tools/call", {
            "name": "loomind_work",
            "arguments": {"action": "inbox", "project_slug": "ink-frame"},
        }, req_id=3, token=args.token)
        print(json.dumps(res, ensure_ascii=False, indent=2)[:1000])
    elif args.step == "progress":
        res = mcp_call(args.url, "tools/call", {
            "name": "loomind_work",
            "arguments": {
                "action": "progress",
                "project_slug": "ink-frame",
                "workflow_id": "dual-display",
                "task_id": "F01",
                "instance_id": "s1",
                "by": "Codex 01",
                "text": "外部 MCP 实时上报：断连重试与回执验证通过",
            },
        }, req_id=3, token=args.token)
        print(json.dumps(res, ensure_ascii=False, indent=2)[:1000])
    elif args.step == "message":
        res = mcp_call(args.url, "tools/call", {
            "name": "loomind_work",
            "arguments": {
                "action": "message",
                "project_slug": "ink-frame",
                "workflow_id": "dual-display",
                "from_task": "F01",
                "task_id": "F04",
                "kind": "info",
                "instance_id": "s1",
                "by": "Codex 01",
                "text": "已通过外部 MCP 同步最新回执说明，请查收",
            },
        }, req_id=3, token=args.token)
        print(json.dumps(res, ensure_ascii=False, indent=2)[:1000])


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[MCP FAIL] {exc}", file=sys.stderr)
        sys.exit(1)
