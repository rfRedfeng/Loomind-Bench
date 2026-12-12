#!/usr/bin/env python3
"""Send synthetic usage through the same SDK and endpoints as real collectors."""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collector_sdk import build_report, register, send_report


PLUGIN = "usage-tracker"
SOURCE = "usage-demo"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default="http://127.0.0.1:8135")
    parser.add_argument("--register", action="store_true", help="Register once with LOOMIND_WRITE_TOKEN")
    parser.add_argument("--tokens", type=int, default=245000)
    parser.add_argument("--failed", action="store_true", help="Demonstrate a failure and keep the last good snapshot")
    args = parser.parse_args()
    if args.tokens < 0:
        parser.error("--tokens must be non-negative")
    token = os.environ.get("LOOMIND_COLLECTOR_TOKEN")
    if not token:
        parser.error("set LOOMIND_COLLECTOR_TOKEN to auth.collector_tokens['usage-tracker']")
    if args.register:
        admin = os.environ.get("LOOMIND_WRITE_TOKEN")
        if not admin:
            parser.error("--register requires LOOMIND_WRITE_TOKEN")
        register(args.server, PLUGIN, admin, {
            "name": "用量采集演示",
            "sources": [{"id": SOURCE, "name": "SDK 演示来源", "scope": "仅使用虚构用量"}],
        })
    stamp = datetime.now(ZoneInfo("Asia/Shanghai"))
    day = stamp.date().isoformat()
    count = args.tokens
    cost = round(count / 1_000_000, 2)
    totals = {"tokens": count, "input": count * 4 // 5, "cost": cost}
    totals["output"] = count - totals["input"]
    payload = {
        "generated": stamp.isoformat(timespec="seconds"), "pc_status": "ok",
        "brief": "采集器 SDK 上报的虚构用量。",
        "totals": totals, "sources": [{"key": SOURCE, "name": "SDK 演示来源", **totals}],
        "days": {day: {"total": count, "byd": {SOURCE: count}}}, "day_cost": {day: cost},
    }
    body = build_report({}, "failed", "演示采集失败") if args.failed else build_report(payload)
    body["source_results"] = [{"source_id": SOURCE, "status": body["status"],
                               "count": None if args.failed else 1, "error": body["error"]}]
    receipt = send_report(args.server, PLUGIN, token, body)
    print(json.dumps(receipt, ensure_ascii=False))
    return 1 if args.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
