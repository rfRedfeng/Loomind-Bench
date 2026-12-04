#!/usr/bin/env python3
"""Optional plugin reporting build artifact version files and CI report snapshots."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from collector_sdk import build_report, deliver


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Optional artifact-ci collector")
    parser.add_argument("--config", required=True, help="Path to plugin config JSON")
    parser.add_argument("--dry-run", action="store_true", help="Print payload without posting")
    args = parser.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    artifacts = []
    errors = []
    valid = 0
    for name, fpath in (cfg.get("version_files") or {}).items():
        p = Path(str(fpath)).expanduser()
        try:
            ver = p.read_text(encoding="utf-8").strip()
            if not ver:
                raise ValueError("empty version file")
            valid += 1
        except Exception as exc:
            ver = None
            errors.append("%s: %s" % (name, exc))
        artifacts.append({"name": name, "version": ver})

    ci_data: Any = None
    data_at = None
    ci_path = str(cfg.get("ci_report_path") or "").strip()
    if ci_path:
        try:
            ci_data = json.loads(Path(ci_path).expanduser().read_text(encoding="utf-8"))
            valid += 1
            data_at = datetime.fromtimestamp(Path(ci_path).expanduser().stat().st_mtime).astimezone().isoformat(timespec="seconds")
        except Exception as exc:
            errors.append("CI report: %s" % exc)

    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "artifacts": artifacts,
        "ci": ci_data,
    }
    if not artifacts and not ci_path:
        errors.append("No artifact or CI inputs configured")
    status = "failed" if not valid else ("partial" if errors else "ok")
    return deliver(cfg, "artifact-ci", build_report(payload, status, "; ".join(errors), data_at=data_at), args.dry_run, count=valid)



if __name__ == "__main__":
    raise SystemExit(main())
