"""Compact value-shape descriptions shared by page and business data APIs."""
from __future__ import annotations

from typing import Any


def shape_of(value: Any, depth: int = 0) -> str:
    """Return a compact description such as ``sessions[12] {date, name}``."""
    if isinstance(value, list):
        if not value:
            return "[]"
        head = value[0]
        if isinstance(head, dict) and depth == 0:
            keys = ", ".join(list(head.keys())[:8])
            more = "…" if len(head) > 8 else ""
            return "[%d] {%s%s}" % (len(value), keys, more)
        return "[%d]" % len(value)
    if isinstance(value, dict):
        if depth >= 2:
            return "{…}"
        parts = ["%s:%s" % (key, shape_of(item, depth + 1))
                 for key, item in list(value.items())[:8]]
        return "{%s}" % ", ".join(parts)
    if value is None:
        return "null"
    return type(value).__name__
