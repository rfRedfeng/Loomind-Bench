#!/usr/bin/env python3
"""Optional plugin syncing local Markdown notes into Loomind ideas."""
from __future__ import annotations

import argparse
import json
import os
import re
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


def parse_markdown_note(path: Path) -> Dict[str, Any]:
    txt = path.read_text(encoding="utf-8", errors="replace")
    meta: Dict[str, str] = {}
    body = txt
    if txt.startswith("---"):
        end = txt.find("\n---", 3)
        if end > 0:
            for line in txt[3:end].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"\'')
            body = txt[end + 4 :]

    title = meta.get("title")
    if not title:
        m = re.search(r"^#\s+(.+)$", body, re.M)
        title = m.group(1).strip() if m else path.stem

    plain = re.sub(r"[#>*`\-\[\]\(\)!|]", " ", body)
    plain = re.sub(r"\s+", " ", plain).strip()
    slug = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fa5]+", "-", path.stem).strip("-")[:60] or path.stem
    return {
        "slug": slug,
        "title": title,
        "type": meta.get("type") or meta.get("category") or "待整理",
        "stage": meta.get("stage") or "想法",
        "project": meta.get("project") or "",
        "excerpt": plain[:200],
        "body": body[:12000],
        "date": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d"),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Optional markdown-notes collector")
    parser.add_argument("--config", required=True, help="Path to plugin config JSON")
    parser.add_argument("--dry-run", action="store_true", help="Print payload without posting")
    args = parser.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    ndir = Path(cfg.get("notes_dir") or "").expanduser()
    items: List[Dict[str, Any]] = []
    if ndir.exists():
        for md_file in sorted(ndir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True):
            items.append(parse_markdown_note(md_file))

    payload = {
        "kind": "ideas",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "items": items,
    }
    if args.dry_run:
        print(json.dumps({"status": "ok", "error": "", "payload": payload}, ensure_ascii=False, indent=2))
        return 0

    token = os.environ.get(cfg.get("token_env") or "LOOMIND_WRITE_TOKEN", "")
    plugin_id = str(cfg.get("plugin_id") or "markdown-notes").strip() or "markdown-notes"
    url = "%s/api/v1/ingest/%s" % ((cfg.get("server_url") or "http://127.0.0.1:8130").rstrip("/"), plugin_id)
    req = urllib.request.Request(
        url,
        data=json.dumps({"status": "ok", "error": "", "payload": payload}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20):
        pass
    print("Ingested %d notes." % len(items))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
