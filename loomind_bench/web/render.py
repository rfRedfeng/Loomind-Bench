"""Rendering helpers, safe markdown conversion, and view-model builders for Jinja2 templates."""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from markupsafe import Markup, escape

from loomind_bench.config import SiteConfig
from loomind_bench.i18n import LocaleContext
from loomind_bench.i18n.messages import N_
from babel.dates import get_day_names


NAV_SPEC: List[Tuple[str, str, str]] = [
    ("now", N_("Collaboration"), "/now"),
    ("overview", N_("Overview"), "/"),
    ("projects", N_("Projects"), "/projects"),
    ("ideas", N_("Ideas"), "/ideas"),
    ("calendar", N_("Calendar"), "/calendar"),
    ("activity", N_("Activity"), "/activity"),
    ("usage", N_("Usage"), "/usage"),
]

NAV_LOW_SPEC: List[Tuple[str, str, str]] = [
    ("connections", N_("Connections"), "/connections"),
    ("settings", N_("Settings"), "/settings"),
]

ICONS: Dict[str, str] = {
    "now": "M13 2L4 14h7l-1 8 9-12h-7l1-8z",
    "overview": "M3 3h7v7H3zM14 3h7v4h-7zM14 10h7v11h-7zM3 13h7v8H3z",
    "projects": "M3 6h6l2 2h10v11H3z",
    "ideas": "M5 4h14v16H5zM8 8h8M8 12h8M8 16h5",
    "calendar": "M4 5h16v15H4zM4 9h16M8 3v4M16 3v4",
    "activity": "M3 12h4l2 5 4-11 2 6h6",
    "usage": "M4 20V10M9 20V4M14 20v-7M19 20V7",
    "custom": "M4 6h16M4 12h16M4 18h10",
    "connections": "M9 15l6-6M7.5 12.5l-1.8 1.8a3.5 3.5 0 004.9 4.9l1.8-1.8M16.5 11.5l1.8-1.8a3.5 3.5 0 00-4.9-4.9l-1.8 1.8",
    "settings": "M12 9a3 3 0 100 6 3 3 0 000-6zM4 12h2M18 12h2M12 4v2M12 18v2",
}


def shorten(s: Any, n: int) -> str:
    txt = re.sub(r"\s+", " ", str(s or "").strip())
    return txt if len(txt) <= n else txt[: max(1, n - 1)] + "…"


def rel_day(date_str: str, ctx: LocaleContext | None = None) -> str:
    return (ctx or LocaleContext("zh-CN")).relative_day(date_str)


def fmt_ts(s: Any) -> str:
    txt = str(s or "")
    if len(txt) >= 16 and txt[4] == "-":
        return "%s %s" % (txt[5:10], txt[11:16])
    return txt or "—"


def _safe_href(raw_url: str) -> str:
    u = str(raw_url or "").strip()
    if u.startswith(("http://", "https://", "/", "#")):
        return str(escape(u))
    return "#"


def md_to_html(md: str) -> Markup:
    """Safely render markdown subset to HTML (escaped before formatting)."""
    out: List[str] = []
    buf: List[str] = []
    in_list = False
    in_table = False

    def inline(s: str) -> str:
        txt = str(escape(s))
        txt = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", txt)
        txt = re.sub(r"`(.+?)`", r"<code>\1</code>", txt)
        txt = re.sub(r"!\[\[(.+?)\]\]", r"", txt)

        def _link(m: re.Match) -> str:
            label = m.group(1)
            href = _safe_href(m.group(2))
            return '<a href="%s" rel="noopener">%s</a>' % (href, label)

        txt = re.sub(r"\[(.+?)\]\((.+?)\)", _link, txt)
        return txt

    def flush() -> None:
        if buf:
            out.append("<p>%s</p>" % inline(" ".join(buf)))
            buf.clear()

    for raw in (md or "").splitlines():
        line = raw.rstrip()
        stripped = line.strip()

        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 2:
            flush()
            if in_list:
                out.append("</ul>")
                in_list = False
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
                continue
            if not in_table:
                out.append(
                    '<table class="mdt"><thead><tr>%s</tr></thead><tbody>'
                    % "".join("<th>%s</th>" % inline(c) for c in cells)
                )
                in_table = True
            else:
                out.append("<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c) for c in cells))
            continue

        if in_table:
            out.append("</tbody></table>")
            in_table = False

        if not stripped:
            flush()
            if in_list:
                out.append("</ul>")
                in_list = False
            continue

        m = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m:
            flush()
            if in_list:
                out.append("</ul>")
                in_list = False
            lvl = min(len(m.group(1)) + 1, 4)
            out.append("<h%d>%s</h%d>" % (lvl, inline(m.group(2)), lvl))
            continue

        if re.match(r"^\s*[-*]\s+", line):
            flush()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append("<li>%s</li>" % inline(re.sub(r"^\s*[-*]\s+", "", line)))
            continue

        if stripped.startswith(">"):
            flush()
            out.append("<blockquote>%s</blockquote>" % inline(stripped.lstrip("> ")))
            continue

        if re.match(r"^-{3,}$", stripped):
            flush()
            out.append("<hr>")
            continue

        buf.append(stripped)

    flush()
    if in_list:
        out.append("</ul>")
    if in_table:
        out.append("</tbody></table>")
    return Markup("".join(out))


def build_nav_context(config: SiteConfig, active: str, role: str, ctx: LocaleContext | None = None, locale: str = "") -> Dict[str, Any]:
    ctx = ctx or LocaleContext(config.default_locale)
    nav_main = [
        {"id": pid, "label": ctx.t(label), "href": href, "icon": ICONS.get(pid, ""), "active": pid == active}
        for pid, label, href in NAV_SPEC
        if config.module_enabled(pid)
    ]
    for cp in config.custom_pages:
        if config.modules.get(cp.id, True):
            nav_main.append(
                {
                    "id": cp.id,
                    "label": cp.label_for(locale),
                    "href": cp.route,
                    "icon": cp.icon or ICONS["custom"],
                    "active": cp.id == active,
                }
            )
    nav_low = [
        {"id": pid, "label": ctx.t(label), "href": href, "icon": ICONS.get(pid, ""), "active": pid == active}
        for pid, label, href in NAV_LOW_SPEC
        if config.module_enabled(pid)
    ]
    extra_static = config.resolved_extra_static_dir()
    has_custom_css = bool(extra_static and (extra_static / "custom.css").exists())
    return {
        "nav_main": nav_main,
        "nav_low": nav_low,
        "has_custom_css": has_custom_css,
        "today_mmdd": date.today().strftime("%m-%d"),
        "can_write": role == "write",
        "role": role,
        "auth_enabled": config.auth.enabled,
        "site_title": config.site_title,
        "site_subtitle": config.site_subtitle,
    }


def build_calendar_viewmodel(projects: List[Dict[str, Any]], schedule: Dict[str, Any], ctx: LocaleContext | None = None) -> Dict[str, Any]:
    ctx = ctx or LocaleContext()
    marks: Dict[str, List[Tuple[str, str]]] = {}
    for p in projects:
        if p.get("deadline"):
            marks.setdefault(p["deadline"], []).append(("deadline", ctx.t("%(name)s delivery", name=p["name"].split(" · ")[0])))
    for it in (schedule.get("items") or []):
        if it.get("date"):
            marks.setdefault(it["date"], []).append(("plan", it.get("title") or ""))

    today = date.today()
    months_meta: List[Tuple[int, int]] = []
    y, m = today.year, today.month
    for _ in range(2):
        months_meta.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1

    months: List[Dict[str, Any]] = []
    for yy, mm in months_meta:
        wd = date(yy, mm, 1).weekday()
        dim = calendar.monthrange(yy, mm)[1]
        cells: List[Dict[str, Any]] = [{"out": True} for _ in range(wd)]
        for day_num in range(1, dim + 1):
            cur = date(yy, mm, day_num)
            key = cur.isoformat()
            evs = [
                {"kind": k, "label": shorten(t, 12)}
                for k, t in (marks.get(key) or [])[:3]
            ]
            cells.append(
                {
                    "out": False,
                    "day": day_num,
                    "today": cur == today,
                    "past": cur < today,
                    "events": evs,
                }
            )
        months.append({"year": yy, "month": mm, "weeks": [get_day_names("abbreviated", locale=ctx.babel_locale)[i] for i in range(7)], "label": ctx.date(date(yy, mm, 1), "LLLL yyyy"), "cells": cells})

    listing = [
        {
            "date": d,
            "summary": " · ".join(t for _, t in v),
            "tag": ctx.t("Delivery") if any(k == "deadline" for k, _ in v) else ctx.t("Scheduled"),
        }
        for d, v in sorted(marks.items())
    ]

    return {
        "months": months,
        "listing": listing,
    }


def build_usage_viewmodel(usage: Dict[str, Any], ctx: LocaleContext | None = None) -> Dict[str, Any]:
    ctx = ctx or LocaleContext()
    if not usage:
        return {"has_data": False}
    palette = ["#4c8dff", "#f0883e", "#3fb950", "#d2a8ff", "#f778ba", "#39c5cf", "#e3b341", "#ff7b72", "#8b949e", "#a5d6ff"]
    sources = usage.get("sources") or []
    days = usage.get("days") or {}
    day_cost = usage.get("day_cost") or {}
    tot = usage.get("totals") or {}
    models = usage.get("models") or []
    agent_models = usage.get("agent_models") or []

    key_col = {s.get("key"): palette[i % len(palette)] for i, s in enumerate(sources)}
    name_of = {s.get("key"): (s.get("name") or s.get("key")) for s in sources}

    def human(n: Any) -> str:
        return ctx.number(int(n or 0), compact=True)

    def money(x: Any) -> str:
        return ctx.money(float(x or 0), usage.get("currency") or "USD")

    def day_tokens(k: str) -> int:
        return int(((days.get(k) or {}).get("total")) or 0)

    today = datetime.now().date()
    tkey = today.strftime("%Y-%m-%d")
    ykey = (today - timedelta(days=1)).strftime("%Y-%m-%d")
    t_tok, y_tok = day_tokens(tkey), day_tokens(ykey)
    t_cost, y_cost = float(day_cost.get(tkey) or 0), float(day_cost.get(ykey) or 0)

    last7 = [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
    w7 = sum(day_tokens(k) for k in last7)
    w7c = sum(float(day_cost.get(k) or 0) for k in last7)
    active7 = len([k for k in last7 if day_tokens(k) > 0])
    active = len([k for k in days if day_tokens(k) > 0]) or 1

    if y_tok <= 0:
        dt_txt, dt_cls = (ctx.t("New"), "up") if t_tok > 0 else ("—", "flat")
    else:
        ratio = 100.0 * (t_tok - y_tok) / y_tok
        dt_txt, dt_cls = ("↑ %.0f%%" % ratio, "up") if ratio >= 0 else ("↓ %.0f%%" % abs(ratio), "down")

    tiles = [
        {"label": ctx.t("Today"), "value": human(t_tok), "delta": dt_txt, "delta_cls": dt_cls,
         "note": ctx.t("%(cost)s · Yesterday: %(tokens)s", cost=money(t_cost), tokens=human(y_tok))},
        {"label": ctx.t("Yesterday"), "value": human(y_tok), "delta": "", "delta_cls": "", "note": money(y_cost)},
        {"label": ctx.t("Last 7 days"), "value": human(w7), "delta": "", "delta_cls": "",
         "note": ctx.t("%(cost)s · Active days: %(days)s", cost=money(w7c), days=ctx.number(active7))},
        {"label": ctx.t("All time"), "value": human(tot.get("tokens")), "delta": "", "delta_cls": "",
         "note": ctx.t("%(cost)s · Active days: %(days)s", cost=money(tot.get("cost")), days=ctx.number(active))},
        {"label": ctx.t("Daily average"), "value": human(int(tot.get("tokens") or 0) / active), "delta": "", "delta_cls": "",
         "note": ctx.t("Total divided by active days")},
    ]

    avg7 = (w7 / 7.0) if w7 else 0
    pct_today = int(min(100, round(100.0 * t_tok / avg7))) if avg7 else 0
    bar_tone = "good" if pct_today < 90 else ("warn" if pct_today < 130 else "bad")

    vals = sorted([day_tokens(k) for k in days if day_tokens(k) > 0])
    q1 = vals[int(len(vals) * 0.25)] if vals else 1
    q2 = vals[int(len(vals) * 0.55)] if vals else 1
    q3 = vals[int(len(vals) * 0.85)] if vals else 1

    def lv(v: int) -> int:
        if v <= 0:
            return 0
        if v >= q3:
            return 4
        if v >= q2:
            return 3
        if v >= q1:
            return 2
        return 1

    start = (today - timedelta(days=today.weekday() % 7)) - timedelta(days=25 * 7)
    heat_cells = []
    cur = start
    while cur <= today:
        s = cur.strftime("%Y-%m-%d")
        slot = days.get(s) or {}
        v = int(slot.get("total") or 0)
        byd = slot.get("byd") or {}
        detail = "%s · %s tokens · %s" % (s, "{:,}".format(v), money(day_cost.get(s) or 0))
        if byd:
            parts = sorted(byd.items(), key=lambda x: -x[1])[:5]
            detail += " ｜ " + " · ".join("%s %s" % (name_of.get(k, k), human(n)) for k, n in parts)
        else:
            detail += " | " + ctx.t("No records")
        heat_cells.append({"lv": lv(v), "day": s, "detail": detail})
        cur = cur + timedelta(days=1)

    recent14 = [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(13, -1, -1)]
    maxv = max([day_tokens(k) for k in recent14] or [1]) or 1
    bar_cols = []
    for k in recent14:
        byd = (days.get(k) or {}).get("byd") or {}
        segs = [
            {
                "title": "%s %s" % (name_of.get(key, key), human(n)),
                "height": round(max(1.5, 100.0 * float(n) / maxv), 1),
                "color": key_col.get(key, "#666"),
            }
            for key, n in sorted(byd.items(), key=lambda x: -x[1])
        ]
        bar_cols.append({"label": k[5:], "total": human(day_tokens(k)) if day_tokens(k) else "", "segs": segs})

    agent_rows = []
    total_all = int(tot.get("tokens") or 0) or 1
    for s in sources:
        key = s.get("key")
        t_today = int(((days.get(tkey) or {}).get("byd") or {}).get(key) or 0)
        t_w7 = sum(int(((days.get(k) or {}).get("byd") or {}).get(key) or 0) for k in last7)
        t_all = int(s.get("tokens") or 0) or 1
        agent_rows.append(
            {
                "name": s.get("name") or key,
                "color": key_col.get(key, "#666"),
                "today": human(t_today),
                "w7": human(t_w7),
                "input": human(s.get("input")),
                "output": human(s.get("output")),
                "cache": human(s.get("cache")),
                "cache_pct": int(round(100.0 * int(s.get("cache") or 0) / t_all)),
                "cost": money(s.get("cost")),
                "share_pct": max(1, int(round(100.0 * t_all / total_all))),
            }
        )

    model_rows = []
    for am in agent_models:
        key = am.get("key")
        for j, m in enumerate((am.get("models") or [])[:8]):
            c0 = float(m.get("cost") or 0)
            model_rows.append(
                {
                    "agent": name_of.get(key, key) if j == 0 else "",
                    "color": key_col.get(key, "#666") if j == 0 else "",
                    "model": m.get("name") or "",
                    "unpriced": c0 == 0,
                    "tokens": human(m.get("tokens")),
                    "cost": money(c0),
                }
            )
    if not model_rows:
        for m in models[:12]:
            model_rows.append(
                {
                    "agent": "—",
                    "color": "",
                    "model": m.get("name") or "",
                    "unpriced": float(m.get("cost") or 0) == 0,
                    "tokens": human(m.get("tokens")),
                    "cost": money(m.get("cost")),
                }
            )

    return {
        "has_data": True,
        "generated": usage.get("generated") or "",
        "pc_status": usage.get("pc_status") or "unknown",
        "pc_last_ok": usage.get("pc_last_ok") or "",
        "tiles": tiles,
        "today_human": human(t_tok),
        "avg7_human": human(int(avg7)),
        "pct_today": pct_today,
        "bar_tone": bar_tone,
        "heat_cells": heat_cells,
        "bar_cols": bar_cols,
        "legend_sources": [{"name": s.get("name") or s.get("key"), "color": key_col.get(s.get("key"), "#666")} for s in sources],
        "agent_rows": agent_rows,
        "model_rows": model_rows,
        "notes": usage.get("notes") or [],
    }
