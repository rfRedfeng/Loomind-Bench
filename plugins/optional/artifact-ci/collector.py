#!/usr/bin/env python3
"""Optional plugin reporting build artifact version files and CI report snapshots."""
from __future__ import annotations

import argparse
import json
import os
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Optional artifact-ci collector")
    parser.add_argument("--config", required=True, help="Path to plugin config JSON")
    parser.add_argument("--dry-run", action="store_true", help="Print payload without posting")
    args = parser.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    artifacts = []
    for name, fpath in (cfg.get("version_files") or {}).items():
        p = Path(str(fpath)).expanduser()
        ver = p.read_text(encoding="utf-8", errors="replace").strip() if p.exists() else None
        artifacts.append({"name": name, "version": ver})

    ci_data: Any = None
    ci_path = str(cfg.get("ci_report_path") or "").strip()
    if ci_path and Path(ci_path).expanduser().exists():
        ci_data = json.loads(Path(ci_path).expanduser().read_text(encoding="utf-8"))

    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "artifacts": artifacts,
        "ci": ci_data,
    }
    if args.dry_run:
        print(json.dumps({"status": "ok", "error": "", "payload": payload}, ensure_ascii=False, indent=2))
        return 0

    token = os.environ.get(cfg.get("token_env") or "LOOMIND_WRITE_TOKEN", "")
    plugin_id = str(cfg.get("plugin_id") or "artifact-ci").strip() or "artifact-ci"
    url = "%s/api/v1/ingest/%s" % ((cfg.get("server_url") or "http://127.0.0.1:8130").rstrip("/"), plugin_id)
    req = urllib.request.Request(
        url,
        data=json.dumps({"status": "ok", "error": "", "payload": payload}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20):
        pass
    print("Ingested artifact-ci snapshot (%d artifacts)." % len(artifacts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
