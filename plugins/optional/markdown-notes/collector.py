#!/usr/bin/env python3
"""Optional plugin syncing local Markdown notes into Loomind ideas."""
from __future__ import annotations

import argparse
import json
import sys
import re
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


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from collector_sdk import build_report, deliver


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Optional markdown-notes collector")
    parser.add_argument("--config", required=True, help="Path to plugin config JSON")
    parser.add_argument("--dry-run", action="store_true", help="Print payload without posting")
    args = parser.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    ndir = Path(cfg.get("notes_dir") or "").expanduser()
    items: List[Dict[str, Any]] = []
    errors = []
    if cfg.get("notes_dir") and ndir.is_dir():
        for md_file in sorted(ndir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                items.append(parse_markdown_note(md_file))
            except Exception as exc:
                errors.append("%s: %s" % (md_file.name, exc))

    payload = {
        "kind": "ideas",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "items": items,
    }
    if not cfg.get("notes_dir") or not ndir.is_dir():
        errors.append("Notes directory does not exist")
    status = ("partial" if items else "failed") if errors else "ok"
    return deliver(cfg, "markdown-notes", build_report(payload, status, "; ".join(errors)), args.dry_run, count=len(items))



if __name__ == "__main__":
    raise SystemExit(main())
