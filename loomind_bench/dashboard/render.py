#!/usr/bin/env python3
"""Loomind 生成器 v10 —— 左侧统一导航，各页面独立布局。纯标准库，Python 3.6 兼容。"""
import calendar
import json
import re
from datetime import date, datetime, timedelta
from html import escape, unescape
from urllib.parse import quote, urlsplit

NAV = [("overview", "总览", "index.html"), ("projects", "项目", "projects.html"),
       ("tasks", "待办", "tasks.html"),
        ("finance", "财务", "finance.html"),
       ("ideas", "想法", "ideas.html"), ("calendar", "日程", "calendar.html"),
       ("activity", "动态", "activity.html"),
        ("letters", "来信", "letters.html"),
        ("usage", "用量", "usage.html")]
NAV_LOW = [("connections", "数据连接", "connections.html"), ("settings", "设置", "settings.html")]
ICON = {
    "tasks": "M5 4h14v16H5zM8 9l2 2 4-4M8 15h8",
    "finance": "M3 20h18M6 20V11M12 20V5M18 20v-6",
    "overview": "M3 3h7v7H3zM14 3h7v4h-7zM14 10h7v11h-7zM3 13h7v8H3z",
    "projects": "M3 6h6l2 2h10v11H3z",
    "ideas": "M5 4h14v16H5zM8 8h8M8 12h8M8 16h5",
    "calendar": "M4 5h16v15H4zM4 9h16M8 3v4M16 3v4",
    "activity": "M3 12h4l2 5 4-11 2 6h6",
    "connections": "M9 15l6-6M7.5 12.5l-1.8 1.8a3.5 3.5 0 004.9 4.9l1.8-1.8M16.5 11.5l1.8-1.8a3.5 3.5 0 00-4.9-4.9l-1.8 1.8",
    "letters": "M3 6h18v12H3zM3 7l9 6 9-6",
    "usage": "M4 20V10M9 20V4M14 20v-7M19 20V7",
    "settings": "M12 9a3 3 0 100 6 3 3 0 000-6zM4 12h2M18 12h2M12 4v2M12 18v2",
}
WEEK = ["一", "二", "三", "四", "五", "六", "日"]
CSS_FILE = "/static/dashboard.css"


def esc(s):
    return escape("" if s is None else str(s), quote=True)


def shorten(s, n):
    s = re.sub(r"\s+", " ", (s or "").strip())
    return s if len(s) <= n else s[:n - 1] + "…"


def D(s):
    y, m, d = str(s).split("-")[:3]
    return date(int(y), int(m), int(d))


def days_to(s):
    try:
        return (D(s) - date.today()).days
    except Exception:
        return None


def rel_day(s):
    try:
        n = (date.today() - D(s)).days
    except Exception:
        return s
    return "今天" if n == 0 else ("昨天" if n == 1 else "%d月%d日" % (D(s).month, D(s).day))


def md2html(md):
    """极简 Markdown → HTML：标题、段落、列表、引用、表格、加粗、行内代码。"""
    out, buf = [], []
    in_list = False
    in_table = False

    in_table_flag = [False]

    def inline(s):
        s = esc(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
        s = re.sub(r"!\[\[(.+?)\]\]", r"", s)
        def link(match):
            label, href = match.groups()
            try:
                scheme = urlsplit(unescape(href)).scheme.lower()
            except ValueError:
                return label
            return '<a href="%s">%s</a>' % (href, label) if scheme in {"https", "http", "mailto"} else label
        s = re.sub(r"\[(.+?)\]\((.+?)\)", link, s)
        return s

    def flush():
        if buf:
            out.append("<p>%s</p>" % inline(" ".join(buf)))
            del buf[:]

    list_flag = [False]

    for raw in (md or "").splitlines():
        line = raw.rstrip()
        stripped = line.strip()

        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 2:
            flush()
            if list_flag[0]:
                out.append("</ul>")
                list_flag[0] = False
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
                continue
            if not in_table_flag[0]:
                out.append('<table class="mdt"><thead><tr>%s</tr></thead><tbody>' %
                           "".join("<th>%s</th>" % inline(c) for c in cells))
                in_table_flag[0] = True
            else:
                out.append("<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c) for c in cells))
            continue

        if in_table_flag[0]:
            out.append("</tbody></table>")
            in_table_flag[0] = False

        if not stripped:
            flush()
            if list_flag[0]:
                out.append("</ul>")
                list_flag[0] = False
            continue

        m = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m:
            flush()
            if list_flag[0]:
                out.append("</ul>")
                list_flag[0] = False
            lvl = min(len(m.group(1)) + 1, 4)
            out.append("<h%d>%s</h%d>" % (lvl, inline(m.group(2)), lvl))
            continue

        if re.match(r"^\s*[-*]\s+", line):
            flush()
            if not list_flag[0]:
                out.append("<ul>")
                list_flag[0] = True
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
    if list_flag[0]:
        out.append("</ul>")
    if in_table_flag[0]:
        out.append("</tbody></table>")
    return "".join(out)


def icon(pid):
    return ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" '
            'stroke-linecap="round" stroke-linejoin="round"><path d="%s"/></svg>' % ICON.get(pid, ""))


def shell(active, crumb, center, ctx="", prefix="", search=None, body_class="", page_class="page--wide"):
    tnav, drawer_main, mnav = [], [], []
    for pid, label, href in NAV:
        cls = ' class="on" aria-current="page"' if pid == active else ""
        item = '<a href="%s%s"%s>%s<span>%s</span></a>' % (prefix, href, cls, icon(pid), label)
        tnav.append(item)
        drawer_main.append(item)
        mnav.append(item)

    drawer_low, tb_utils = [], []
    for pid, label, href in NAV_LOW:
        cls = ' class="on" aria-current="page"' if pid == active else ""
        drawer_low.append('<a href="%s%s"%s>%s<span>%s</span></a>' % (prefix, href, cls, icon(pid), label))
        mnav.append('<a href="%s%s"%s>%s<span>%s</span></a>' % (prefix, href, cls, icon(pid), label))
        tb_utils.append('<a class="tb-util%s" href="%s%s" title="%s">%s<span class="tb-util-txt">%s</span></a>'
                        % (" on" if pid == active else "", prefix, href, esc(label), icon(pid), esc(label)))

    sch = ('<input class="search tb-search" id="q" type="search" placeholder="搜索%s">' % search) if search else ""
    today = date.today()
    ctx_html = ('<aside class="ctx">%s</aside>' % ctx) if ctx else ""
    cls = "app" + (" has-ctx" if ctx else "") + (" " + body_class if body_class else "")
    pcls = ("page " + page_class).strip() if page_class else "page"

    return """<!DOCTYPE html>
<html lang="zh-CN" data-theme="auto"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s · Loomind</title>
<script>try{var t=localStorage.getItem('theme');if(t&&t!=='auto')document.documentElement.setAttribute('data-theme',t)}catch(e){}</script>
<link rel="stylesheet" href="%s%s"></head><body>
<div class="%s">
  <header class="topbar">
    <div class="topbar-in">
      <div class="tb-left">
        <button class="menu-btn" id="menuBtn" type="button" aria-label="打开菜单" aria-controls="side" aria-expanded="false">☰</button>
        <a class="brand" href="%sindex.html"><span class="mark">Loomind<span class="dot">.</span></span></a>
        <span class="sync-pill" title="最近同步日期"><span class="live"></span><span>%s</span></span>
        <span class="crumb tb-crumb">%s</span>
      </div>
      <nav class="tnav" aria-label="主导航">%s</nav>
      <div class="tb-right">%s%s<button class="icon" id="tgl" type="button" title="切换浅色 / 深色">◐</button></div>
    </div>
  </header>
  <nav class="mnav" aria-label="快捷导航">%s</nav>
  <aside class="side drawer" id="side" aria-label="工作空间菜单">
    <div class="side-top">
      <a class="brand" href="%sindex.html"><span class="mark">Loomind<span class="dot">.</span></span>
        <span class="sub">个人工作空间</span></a>
      <button class="side-close" id="sideClose" type="button" aria-label="关闭菜单">×</button>
    </div>
    <nav class="nav">%s</nav>
    <nav class="nav low">%s</nav>
    <div class="sync"><span class="live"></span><span>已同步 · %s</span></div>
  </aside>
  <div class="scrim" id="scrim"></div>
  <div class="main">
    <main class="%s">%s</main>
  </div>
  %s
</div>
<script>
(function(){
  var r=document.documentElement;
  document.getElementById('tgl').onclick=function(){
    var c=r.getAttribute('data-theme');
    if(c==='auto')c=matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light';
    var n=c==='dark'?'light':'dark';
    r.setAttribute('data-theme',n);try{localStorage.setItem('theme',n)}catch(e){}
  };
  var mb=document.getElementById('menuBtn'),sc=document.getElementById('sideClose'),sm=document.getElementById('scrim');
  function setNav(open){
    document.body.classList.toggle('nav-open',open);
    if(mb)mb.setAttribute('aria-expanded',String(open));
    if(open&&sc)sc.focus();
    else if(mb)mb.focus();
  }
  if(mb)mb.onclick=function(){setNav(!document.body.classList.contains('nav-open'));};
  if(sc)sc.onclick=function(){setNav(false);};
  if(sm)sm.onclick=function(){setNav(false);};
  document.addEventListener('keydown',function(e){if(e.key==='Escape'&&document.body.classList.contains('nav-open'))setNav(false);});
  var q=document.getElementById('q');
  if(q && !document.querySelector('.library') && !document.querySelector('.proj-dir')){q.oninput=function(){
    var v=q.value.trim().toLowerCase();
    var els=document.querySelectorAll('[data-search]');
    for(var i=0;i<els.length;i++){
      var e=els[i];
      e.style.display=(!v||e.getAttribute('data-search').toLowerCase().indexOf(v)>=0)?'':'none';
    }
  };}
})();
</script>
</body></html>""" % (esc(crumb), "", CSS_FILE, cls, prefix, today.strftime("%m-%d"),
                     esc(crumb), "".join(tnav), sch, "".join(tb_utils), "".join(mnav),
                     prefix, "".join(drawer_main), "".join(drawer_low), today.strftime("%m-%d"),
                     pcls, center, ctx_html)


def kv(rows):
    return "".join('<div class="kv"><span>%s</span><b>%s</b></div>' % (esc(k), v) for k, v in rows)


def _render_hero_focus(p, dl, meta_txt=None, label="当前重点", cta="进入项目工作空间 →", extra_attrs=""):
    """主攻项目通栏整卡（整块可点击，用于总览与项目页保持视觉一致）。"""
    dom = p.get("domain") or ("代码" if p.get("kind") == "code" else "文档")
    if dl is not None:
        timer = ('<div class="hf-timer"><span class="hf-due-lbl">距离截止</span>'
                 '<b class="hf-days">%d<small>天</small></b>'
                 '<span class="hf-date">%s 截止</span></div>' % (dl, esc(p.get("deadline") or "")))
    else:
        timer = ('<div class="hf-timer"><span class="hf-due-lbl">当前阶段</span>'
                 '<b class="hf-days hf-days--txt">%s</b>'
                 '<span class="hf-date">无硬期限</span></div>' % esc(p.get("status") or "推进中"))
    meta_line = ('<p class="hf-meta">%s</p>' % esc(meta_txt)) if meta_txt else ""
    return """<a class="card hero-focus" href="projects/%s.html"%s>
  <div class="hf-main">
    <div class="hf-badges">
      <span class="badge-focus">%s</span>
      <span class="st hot">%s</span>
      <span class="meta-chip">%s</span>
    </div>
    <h3 class="hf-title">%s</h3>
    <p class="hf-what">%s</p>
    <dl class="hf-kv">
      <div class="hf-row"><dt>现状</dt><dd>%s</dd></div>
      <div class="hf-row"><dt>下一步</dt><dd class="accent">%s</dd></div>
    </dl>%s
  </div>
  <div class="hf-side">%s<span class="hero-cta">%s</span></div>
</a>""" % (quote(p["slug"]), extra_attrs, esc(label), esc(p.get("status") or ""), esc(dom),
           esc(p["name"]), esc(p.get("what") or p.get("doing") or ""),
           esc(shorten(p.get("doing"), 96)), esc(shorten(p.get("next"), 86)),
           meta_line, timer, esc(cta))


# ── 总览：清晰四层结构（指标条 → 通栏主攻 → 双列推进 → 运维脉搏 & 想法带） ──
def page_overview(pc, ev, sch, stamp, actions, decs, *, tasks_summary=""):
    pjs = pc["projects"]
    top_pjs = [p for p in pjs if not p.get("parent")]
    children_map = {}
    for p in pjs:
        if p.get("parent"):
            children_map.setdefault(p["parent"], []).append(p)

    ideas = (ev.get("ideas") or {}).get("items") or []
    acts = ev.get("activities") or []
    main = next((p for p in top_pjs if p.get("main")), None)
    doing = [p for p in top_pjs if p.get("status") in ("限期", "进行", "收尾") and not p.get("main")]
    doing.sort(key=lambda p: (0 if p.get("deadline") else 1, p.get("deadline") or "9999"))
    dl = days_to(main["deadline"]) if main and main.get("deadline") else None

    brief = "当前聚焦 %s" % esc(main["name"].split(" · ")[0]) if main else "当前无主攻项目"
    if main and dl is not None:
        brief += "（距 %s 截止 %d 天）" % (main["deadline"][5:].replace("-", "/"), dl)
    brief += "，同步推进 %d 个顶层项目。" % len(doing)

    main_href = ("projects/%s.html" % quote(main["slug"])) if main else "projects.html"
    stats = [
        (main_href, "主攻倒计时", "%d 天" % dl if dl is not None else "—"),
        ("projects.html", "推进中项目", "%d 个" % len(doing)),
        ("#ov-decs", "待确认事项", "%d 项" % len(decs)),
        ("ideas.html", "想法储备", "%d 篇" % len(ideas)),
    ]
    stat_strip = '<div class="stat-strip">%s</div>' % "".join(
        '<a class="stat-seg" href="%s"><span class="ss-k">%s</span><b class="ss-v">%s</b></a>'
        % (href, esc(k), esc(v)) for href, k, v in stats)

    focus_card = _render_hero_focus(main, dl, label="唯一主攻", cta="进入工作空间 →") if main else '<p class="empty">当前未指定主攻项目</p>'

    cards = []
    for p in doing[:6]:
        subs = children_map.get(p["slug"]) or []
        st_cls = "warn" if p.get("status") == "限期" else "doing"
        dom = p.get("domain") or ("代码" if p.get("kind") == "code" else "文档")
        meta_bits = [esc(dom)]
        if p.get("deadline"):
            dd = days_to(p["deadline"])
            if dd is not None:
                meta_bits.append("%s 截止 · %d 天" % (esc(p["deadline"][5:]), dd))
        if p.get("visibility") == "internal":
            meta_bits.append('<span class="badge-int">内部</span>')
        if subs:
            meta_bits.append('<span class="badge-sub">含 %d 个子项目</span>' % len(subs))
        cards.append("""<a class="card proj-card" href="projects/%s.html">
  <div class="card-head"><h3>%s</h3><span class="st %s">%s</span></div>
  <div class="pc-meta">%s</div>
  <p class="card-body">%s</p>
  <div class="card-foot"><span class="nx">下一步 · %s</span><span class="card-go">工作空间 →</span></div>
</a>""" % (
            quote(p["slug"]), esc(p["name"]), st_cls, esc(p.get("status") or ""),
            " · ".join(meta_bits),
            esc(shorten(p.get("what") or p.get("doing"), 108)),
            esc(shorten(p.get("next"), 64))))

    todo = "".join('<li><span class="q">%s</span><span class="qp-pill">%s</span></li>' % (
        esc(d["question"]), esc(d.get("project") or "—")) for d in decs[:4])

    prog = ""
    for a in acts[:5]:
        if a.get("internal"):
            txt = "内部项目提交（细节不公开）"
        else:
            txt = re.sub(r"^(feat|fix|chore|docs|refactor|test|build|ci)(\([^)]*\))?:\s*", "", a["text"])
        prog += '<li><span class="pd">%s</span><span class="pp">%s</span><span class="pt">%s</span></li>' % (
            rel_day(a["date"]), esc(a["project"].split(" · ")[0]), esc(shorten(txt, 56)))

    idea_cards = "".join(
        '<a class="card idea-card" href="ideas.html#%s">'
        '<div class="ic-top"><span class="meta-chip">%s</span><span class="ic-st">%s</span></div>'
        '<h3 class="ic-title">%s</h3>'
        '<span class="ic-date">更新 %s</span></a>' % (
            quote(it["slug"]), esc(it.get("type") or it.get("category") or "想法"),
            esc(it.get("stage") or "待整理"), esc(shorten(it["title"], 38)),
            esc(it.get("date") or "")) for it in ideas[:4])

    center = """<section class="ov-head">
  <div class="ov-head-main"><h1>总览</h1><p class="lede">%s</p></div>
  %s
</section>
<div class="dash">
  <section class="ov-sec">
    <div class="sechead"><h2>当前重点</h2><span class="sec-sub">唯一主攻 · 优先交付</span></div>
    %s
  </section>
  <section class="ov-sec">
    <div class="sechead"><h2>正在推进 <span class="h2n">%d</span></h2><a class="link" href="projects.html">查看全部项目 →</a></div>
    <div class="proj-grid">%s</div>
  </section>
  %s
  <div class="ov-split">
    <section class="ov-sec" id="ov-decs">
      <div class="sechead"><h2>待确认 <span class="h2n">%d</span></h2><a class="link" href="projects.html">去项目页处理 →</a></div>
      <div class="panel feed-panel"><ul class="qlist">%s</ul></div>
    </section>
    <section class="ov-sec">
      <div class="sechead"><h2>最近进展</h2><a class="link" href="activity.html">全部动态 →</a></div>
      <div class="panel feed-panel"><ul class="plist">%s</ul></div>
    </section>
  </div>
  <section class="ov-sec">
    <div class="sechead"><h2>最近想法</h2><a class="link" href="ideas.html">全部 %d 篇想法 →</a></div>
    <div class="ideas-strip">%s</div>
  </section>
</div>""" % (brief, stat_strip, focus_card, len(doing), "".join(cards) or '<div class="empty">无</div>',
             tasks_summary, len(decs), todo or '<li class="empty">无待确认事项</li>',
             prog or '<li class="empty">暂无</li>', len(ideas),
             idea_cards or '<div class="empty">无</div>')
    return shell("overview", "工作空间 / 总览", center, prefix="", page_class="page--wide")


# ── 项目：纯顶层项目目录（子项目收并进父项目）────────────
def page_projects(pc, ev, stamp):
    pjs = pc["projects"]
    top_pjs = [p for p in pjs if not p.get("parent")]
    children_map = {}
    for p in pjs:
        if p.get("parent"):
            children_map.setdefault(p["parent"], []).append(p)

    evp = ev.get("projects") or {}
    mains = [p for p in top_pjs if p.get("main")]
    active_list = [p for p in top_pjs if p.get("status") in ("限期", "进行", "收尾") and not p.get("main")]
    active_list.sort(key=lambda p: (0 if p.get("deadline") else 1, p.get("deadline") or "9999"))
    maint_list = [p for p in top_pjs if p.get("status") == "维持" and not p.get("main")]
    pause_list = [p for p in top_pjs if p.get("status") == "暂停" and not p.get("main")]

    def meta(p):
        r = evp.get(p["slug"], {})
        bits = [p.get("domain") or ("代码" if p.get("kind") == "code" else "文档")]
        if r.get("last_date"):
            bits.append("最近 %s" % r["last_date"])
        if p.get("deadline"):
            dd = days_to(p["deadline"])
            if dd is not None:
                bits.append("%s 截止 · %d 天" % (p["deadline"][5:], dd))
        return " · ".join(bits)

    def _s_attr(p):
        return esc("%s %s %s %s" % (p["name"], p.get("domain") or "", p.get("what") or "", p.get("slug")))

    fbar = (
        '<div class="filter-bar" role="tablist" aria-label="按推进状态筛选">'
        '<button class="fchip on" type="button" data-filter="all">全部 <span>%d</span></button>'
        '<button class="fchip" type="button" data-filter="active">推进中 <span>%d</span></button>'
        '<button class="fchip" type="button" data-filter="maint">维持 <span>%d</span></button>'
        '<button class="fchip" type="button" data-filter="pause">暂停 <span>%d</span></button>'
        '</div>' % (len(top_pjs), len(mains) + len(active_list), len(maint_list), len(pause_list))
    )

    html = [
        '<div class="proj-dir">',
        '<section class="page-head"><h1>项目</h1>'
        '<p class="lede">主攻项目置顶，其余按当前推进状态分组；子项目统一收并至所属父项目内部。</p></section>',
        fbar,
    ]

    for p in mains:
        dl = days_to(p["deadline"]) if p.get("deadline") else None
        html.append('<section class="proj-sec" data-kind="active"><div class="sechead"><h2>主攻</h2><span class="sec-sub">唯一重点</span></div>%s</section>' % (
            _render_hero_focus(p, dl, meta_txt=meta(p), label="主攻项目", cta="进入工作空间 →",
                               extra_attrs=' data-search="%s"' % _s_attr(p))))

    if active_list:
        cards = []
        for p in active_list:
            subs = children_map.get(p["slug"]) or []
            st_cls = "warn" if p.get("status") == "限期" else "doing"
            badges = []
            if p.get("visibility") == "internal":
                badges.append('<span class="badge-int">内部</span>')
            if subs:
                badges.append('<span class="badge-sub">含 %d 个子项目 →</span>' % len(subs))
            cards.append("""<a class="card proj-card" href="projects/%s.html" data-search="%s">
  <div class="card-head"><h3>%s</h3><span class="st %s">%s</span></div>
  <p class="card-body">%s</p>
  <p class="card-doing">现状 · %s</p>
  <div class="card-foot"><span class="m">%s</span><span class="card-foot-r">%s</span></div></a>""" % (
                quote(p["slug"]), _s_attr(p), esc(p["name"]), st_cls, esc(p.get("status")),
                esc(shorten(p.get("what") or p.get("doing"), 108)),
                esc(shorten(p.get("doing"), 72)),
                esc(meta(p)), "".join(badges)))
        html.append('<section class="proj-sec" data-kind="active"><div class="sechead"><h2>推进中 <span class="h2n">%d</span></h2></div><div class="proj-grid">%s</div></section>'
                    % (len(active_list), "".join(cards)))

    def _row_item(p, dim=False):
        subs = children_map.get(p["slug"]) or []
        sub_badge = (' <span class="badge-sub">含 %d 个子项目</span>' % len(subs)) if subs else ""
        return """<li class="row%s" data-search="%s"><a class="row-main" href="projects/%s.html">%s</a>%s
  <span class="row-sub">%s</span><span class="row-meta">%s</span></li>""" % (
            " dim" if dim else "", _s_attr(p), quote(p["slug"]), esc(p["name"]), sub_badge,
            esc(shorten(p.get("what") or p.get("doing"), 76)), esc(meta(p)))

    if maint_list:
        rows = "".join(_row_item(p, dim=False) for p in maint_list)
        html.append('<section class="proj-sec" data-kind="maint"><div class="sechead"><h2>维持 <span class="h2n">%d</span></h2></div><div class="list-card"><ul class="rows">%s</ul></div></section>'
                    % (len(maint_list), rows))

    if pause_list:
        rows = "".join(_row_item(p, dim=True) for p in pause_list)
        html.append('<section class="proj-sec" data-kind="pause"><details class="pause" id="pauseBox"><summary>暂停 · %d 个</summary><div class="list-card"><ul class="rows">%s</ul></div></details></section>'
                    % (len(pause_list), rows))

    html.append("""</div>
<script>
(function(){
  var chips=document.querySelectorAll('.fchip');
  var secs=document.querySelectorAll('.proj-sec');
  var q=document.getElementById('q');
  var pbox=document.getElementById('pauseBox');
  var cur='all';
  function apply(){
    var v=(q&&q.value||'').trim().toLowerCase();
    for(var s=0;s<secs.length;s++){
      var sec=secs[s], kind=sec.getAttribute('data-kind');
      var okK=(cur==='all'||kind===cur);
      var items=sec.querySelectorAll('[data-search]');
      var vis=0;
      for(var i=0;i<items.length;i++){
        var el=items[i];
        var okQ=(!v||(el.getAttribute('data-search')||'').toLowerCase().indexOf(v)>=0);
        el.style.display=(okK&&okQ)?'':'none';
        if(okK&&okQ)vis++;
      }
      sec.style.display=(okK&&vis>0)?'':'none';
    }
    if(pbox && (cur==='pause'||v))pbox.open=true;
  }
  for(var i=0;i<chips.length;i++)chips[i].onclick=function(){
    for(var j=0;j<chips.length;j++)chips[j].classList.remove('on');
    this.classList.add('on');
    cur=this.getAttribute('data-filter');
    apply();
  };
  if(q)q.oninput=apply;
})();
</script>""")

    return shell("projects", "工作空间 / 项目", "".join(html), search="项目", page_class="page--wide")


# ── 项目详情 ───────────────────────────────────────────
def page_ideas(ev, stamp, active_slug=None, prefix=""):
    """单页想法库：左索引 + 右正文，切换靠 JS 不跳转。"""
    items = (ev.get("ideas") or {}).get("items") or []
    if not items:
        return shell("ideas", "想法", '<h1>想法</h1><p class="lede">思维与文章储备库，按内容领域与成熟度检索。</p><p class="empty">还没有记录。</p>', prefix=prefix)


    STAGES = ["想法", "构思中", "方案", "成稿"]
    first = active_slug or items[0]["slug"]

    idx = []
    arts = []
    for it in items:
        itype = it.get("type") or "待整理"
        istage = it.get("stage") or "待整理"
        iproj = it.get("project") or ""
        summary_txt = it.get("excerpt") or ""
        raw_notes = it.get("notes") or []
        notes = sorted(raw_notes or [], key=lambda x: x.get("date") or "")

        idx.append("""<a class="doc%s" href="#%s" data-slug="%s" data-stage="%s"
   data-search="%s"><span class="doc-t">%s</span>
  <span class="doc-m">%s · %s</span><span class="doc-d">%s</span></a>""" % (
            " on" if it["slug"] == first else "", quote(it["slug"]), esc(it["slug"]),
            esc(istage), esc(it["title"] + " " + itype),
            esc(shorten(it["title"], 26)), esc(itype),
            esc(istage), esc(it["date"])))

        body_md = it.get("body") or it.get("excerpt") or ""
        fl = body_md.strip().splitlines()
        if fl and fl[0].startswith("# ") and fl[0][2:].strip() == it["title"].strip():
            body_md = "\n".join(fl[1:])
        nrows = "".join('<div class="tl-item"><span class="tl-d">%s</span>'
                        '<span class="tl-t">%s</span></div>' % (esc(n["date"][5:]), esc(n["text"]))
                        for n in notes)
        arts.append("""<article class="art%s" id="art-%s" data-slug="%s">
  <h1>%s</h1>
  <div class="art-meta">%s · %s%s · 更新 %s</div>
  <div class="key"><div class="slabel">重点</div><p>%s</p></div>
  <div class="md">%s</div>
  <div class="art-foot"><span>来源：%s</span>%s</div>
  %s
</article>""" % (
            "" if it["slug"] == first else " hide", esc(it["slug"]), esc(it["slug"]),
            esc(it["title"]), esc(itype), esc(istage),
            (" · 关联 " + esc(iproj)) if iproj else "",
            esc(it["date"]), esc(shorten(summary_txt, 140)), md2html(body_md),
            "Dashboard 导入" if it.get("source") == "seed" else "工作台",
            ("<span>讨论 %d 次</span>" % len(notes)) if notes else "",
            ('<div class="art-notes"><div class="slabel">讨论记录</div>%s</div>' % nrows) if notes else ""))

    chips = ['<button class="mini-chip on" data-f="all">全部</button>']
    for s in STAGES:
        if any((idea.get("stage") or "待整理") == s for idea in items):
            chips.append('<button class="mini-chip" data-f="%s">%s</button>' % (s, s))

    center = """<section class="page-head"><h1>想法</h1>
<p class="lede">思维与文章储备库，按内容领域与成熟度检索。</p></section>
<div class="library">
  <aside class="lib-idx">
    <input class="search" id="q" type="search" placeholder="搜索想法">
    <div class="mini-filters">%s</div>
    <div class="lib-list">%s</div>
    <details class="quick"><summary>＋ 记录新想法</summary>
      <p class="note-m">通过 MCP 调用 <code>loomind_data</code>，选择 <code>ideas</code> 和 <code>create</code>。</p>
    </details>
  </aside>
  <div class="articles">%s</div>
</div>
<script>
(function(){
  var docs=[].slice.call(document.querySelectorAll('.doc'));
  var arts=[].slice.call(document.querySelectorAll('.art'));
  var chips=[].slice.call(document.querySelectorAll('.mini-chip'));
  var q=document.getElementById('q'), f='all';

  function show(slug, push){
    var found=false;
    for(var i=0;i<arts.length;i++){
      var on=arts[i].getAttribute('data-slug')===slug;
      arts[i].className='art'+(on?'':' hide');
      if(on)found=true;
    }
    if(!found)return;
    for(var j=0;j<docs.length;j++){
      docs[j].className='doc'+(docs[j].getAttribute('data-slug')===slug?' on':'');
    }
    if(push){try{history.replaceState(null,'','#'+slug)}catch(e){location.hash=slug}}
    if(push && window.innerWidth<=959){
      var artEl=document.querySelector('.articles');
      if(artEl)artEl.scrollIntoView({behavior:'smooth',block:'start'});
    } else {
      document.querySelector('.articles').scrollTop=0;
      window.scrollTo(0,0);
    }
  }
  function filter(){
    var v=(q&&q.value||'').trim().toLowerCase();
    for(var i=0;i<docs.length;i++){
      var okS=(f==='all'||docs[i].getAttribute('data-stage')===f);
      var okQ=(!v||(docs[i].getAttribute('data-search')||'').toLowerCase().indexOf(v)>=0);
      docs[i].style.display=(okS&&okQ)?'':'none';
    }
  }
  for(var i=0;i<docs.length;i++)docs[i].onclick=function(e){
    e.preventDefault();
    show(this.getAttribute('data-slug'), true);
  };
  if(q)q.oninput=filter;
  for(var k=0;k<chips.length;k++)chips[k].onclick=function(){
    for(var m=0;m<chips.length;m++)chips[m].classList.remove('on');
    this.classList.add('on'); f=this.getAttribute('data-f'); filter();
  };
  var h=decodeURIComponent((location.hash||'').replace('#',''));
  if(h)show(h,false);
})();
</script>""" % ("".join(chips), "".join(idx), "".join(arts))
    return shell("ideas", "想法", center, prefix=prefix, page_class="page--lib")


# ── 日程：完整月历 ─────────────────────────────────────
def _course_grid(courses):
    days = [(1, u"周一"), (2, u"周二"), (3, u"周三"), (4, u"周四"), (5, u"周五")]
    bucket = {}
    for c in (courses.get("items") or []):
        bucket.setdefault(c.get("day"), []).append(c)
    cols = []
    for d, label in days:
        items = sorted(bucket.get(d) or [], key=lambda x: x.get("start") or 0)
        blocks = "".join(
            '<div class="crs"><b>%s</b><span>%s</span><span>%s \u00b7 %s</span><small>%s</small></div>'
            % (esc(c.get("name")), esc(c.get("periods")), esc(c.get("room")),
               esc(c.get("teacher")), esc(c.get("weeks")))
            for c in items)
        cols.append('<div class="cd"><div class="cd-h">%s</div>%s</div>'
                    % (label, blocks or '<div class="empty">\u2014</div>'))
    other = courses.get("other")
    tail = ('<p class="cnote">%s</p>' % esc(other)) if other else ""
    return '<div class="cgrid">%s</div>%s' % ("".join(cols), tail)


def page_calendar(pc, sch, stamp, courses=None):
    marks = {}
    for p in pc["projects"]:
        if p.get("deadline"):
            marks.setdefault(p["deadline"], []).append(("deadline", "%s 交付" % p["name"].split(" · ")[0]))
    for it in (sch.get("items") or []):
        if it.get("date"):
            marks.setdefault(it["date"], []).append(("plan", it["title"]))

    today = date.today()
    months, y, m = [], today.year, today.month
    for _ in range(2):
        months.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1

    cards = []
    for (yy, mm) in months:
        wd = D("%04d-%02d-01" % (yy, mm)).weekday()
        dim = calendar.monthrange(yy, mm)[1]
        cells = ['<div class="cell out"></div>'] * wd
        for d in range(1, dim + 1):
            cur = date(yy, mm, d)
            key = cur.isoformat()
            cls = "cell" + (" today" if cur == today else (" past" if cur < today else ""))
            evs = marks.get(key, [])
            inner = "".join('<span class="ev %s">%s</span>' % (k, esc(shorten(t, 12))) for k, t in evs[:3])
            cells.append('<div class="%s"><span class="dn">%d</span>%s</div>' % (cls, d, inner))
        cards.append('<div class="card mc"><div class="card-head"><h3>%d 年 %d 月</h3></div>'
                     '<div class="wk">%s</div><div class="mg">%s</div></div>' % (
                         yy, mm, "".join("<span>%s</span>" % w for w in WEEK), "".join(cells)))

    listing = "".join('<li class="row"><span class="row-main">%s</span><span class="row-sub">%s</span>'
                      '<span class="row-meta">%s</span></li>' % (
                          esc(d), esc("、".join(t for _, t in v)),
                          "交付" if any(k == "deadline" for k, _ in v) else "安排")
                      for d, v in sorted(marks.items()))

    sem_start = date(2026, 8, 31)
    wk_num = ((today - sem_start).days // 7) + 1
    if 1 <= wk_num <= 20:
        csub = "当前第 %d 周 · 秋季学期课程表（第 1 周起自 08-31）" % wk_num
    else:
        csub = "秋季学期课程表（第 1 周起自 08-31）"

    center = """<section class="page-head"><h1>日程</h1>
<p class="lede">已确认的刚性时间节点：交付期限与固定日程。</p></section>
<div class="legend"><span class="ev deadline">交付期限</span><span class="ev plan">个人安排</span></div>
<div class="calendars">%s</div>
<h2>每周课程</h2>
<p class="csub">%s</p>
%s
<h2>时间点</h2><div class="list-card"><ul class="rows">%s</ul></div>""" % ("".join(cards), csub, _course_grid(courses or {}), listing or '<li class="empty">暂无</li>')
    return shell("calendar", "工作空间 / 日程", center, page_class="page--wide")


# ── 动态：按日聚合 ─────────────────────────────────────
def page_activity(ev, stamp, workspace_events=()):
    acts = ev.get("activities") or []
    by_day, order = {}, []
    for a in acts:
        if a["date"] not in by_day:
            by_day[a["date"]] = {}
            order.append(a["date"])
        by_day[a["date"]].setdefault(a["project"], []).append(a)

    blocks = []
    for d in order:
        rows = []
        for proj, items in by_day[d].items():
            internal = any(i.get("internal") for i in items)
            if internal:
                summary = "内部项目，%d 次提交（细节不公开）" % len(items)
                raw = ""
            else:
                subs = [re.sub(r"^(feat|fix|chore|docs|refactor|test)(\([^)]*\))?:\s*", "", i["text"])
                        for i in items]
                summary = "；".join(shorten(s, 40) for s in subs[:2])
                if len(subs) > 2:
                    summary += " 等 %d 项" % len(subs)
                raw = "".join('<div class="tl-item"><span class="tl-h">%s</span>'
                              '<span class="tl-t">%s</span></div>' % (esc(i["h"]), esc(i["text"]))
                              for i in items)
            rows.append("""<li class="row row--block">
  <div class="row-head"><span class="row-main">%s</span><span class="row-meta">%d 次提交</span></div>
  <p class="row-sub">%s</p>
  %s</li>""" % (
                esc(proj), len(items), esc(summary),
                ('<details class="adv"><summary>原始提交</summary>%s</details>' % raw) if raw else ""))
        blocks.append('<section class="day"><h2>%s</h2><div class="list-card"><ul class="rows">%s</ul></div></section>' % (
            rel_day(d), "".join(rows)))

    if workspace_events:
        workspace_rows = "".join(
            '<li class="row"><span class="row-main">%s</span><span class="row-sub">%s</span>'
            '<span class="row-meta">%s</span></li>'
            % (esc(event["summary"]), esc(event["project_name"]), esc(event["date"]))
            for event in workspace_events
        )
        blocks.insert(0, '<section class="day"><h2>工作台记录</h2><div class="list-card">'
                      '<ul class="rows">%s</ul></div></section>' % workspace_rows)

    center = """<section class="page-head"><h1>动态</h1>
<p class="lede">按日期聚合的各仓库真实提交记录。</p></section>
%s""" % ("".join(blocks) or '<p class="empty">暂无动态</p>')
    return shell("activity", "工作空间 / 动态", center, page_class="page--wide")


# ── 数据连接 / 设置 ────────────────────────────────────
CONN_ST = {
    "ok": ("采集成功", "done"),
    "stale": ("数据过期", "stale"),
    "unverified": ("待验证", "unver"),
    "failed": ("采集失败", "fail"),
    "empty": ("尚未采集", "unknown"),
    "manual": ("人工维护 · 未接入", "manual"),
}


def fmt_ts(s):
    """2026-11-25T18:13:40+08:00 → 11-25 18:13"""
    s = str(s or "")
    if len(s) >= 16 and s[4] == "-":
        return "%s %s" % (s[5:10], s[11:16])
    return s or "—"


def page_connections(ev, pc, state, stamp, sources, *, live_plugins=(), show_live_link=False):
    spec_map = {x.get("id"): x for x in (sources.get("sources") or [])}
    srcs = []
    for s in (ev.get("sources") or []):
        s2 = dict(s)
        sp = spec_map.get(s2.get("id"))
        if sp:
            if sp.get("scope"):
                s2["scope"] = sp["scope"]
            if sp.get("note"):
                s2["note"] = sp["note"]
        srcs.append(s2)
    run = ev.get("run") or {}
    auto = [s for s in srcs if s.get("mode") == "auto"]
    manual = [s for s in srcs if s.get("mode") != "auto"]
    failed = run.get("failed_ids") or []
    stale = run.get("stale_ids") or []
    unver = run.get("unverified_ids") or []

    if run:
        collected = run.get("auto_collected")
        total = run.get("auto_total")
        head = "采集执行 %s/%s 成功" % (collected, total)
        tail = []
        if failed:
            tail.append("%d 个失败" % len(failed))
        if stale:
            tail.append("%d 个数据过期" % len(stale))
        if unver:
            tail.append("%d 个待验证" % len(unver))
        verdict = ('<b class="run-pill %s">%s</b>' % (
            "bad" if failed else ("warn" if (stale or unver) else "good"),
            head + (("，另有 " + "、".join(tail)) if tail else "，数据均可信")))
        run_rows = [
            ("最近一次采集", fmt_ts(run.get("ended_at"))),
            ("耗时", ("%.1fs" % run["duration_s"]) if run.get("duration_s") is not None else "—"),
            ("自动来源", "%s / %s" % (collected, total)),
            ("数据过期", "%d 个" % len(stale)),
            ("待验证", "%d 个" % len(unver)),
            ("采集失败", "%d 个" % len(failed)),
            ("未接入", "%s 个" % run.get("not_connected", 0)),
        ]
    else:
        verdict = '<b class="run-pill bad">本次采集记录缺失</b>'
        run_rows = [("最近生成", fmt_ts(ev.get("generated_at"))),
                    ("说明", "无 run 记录")]

    runs = (state.get("runs") or [])[-8:]
    hist = "".join(
        '<span class="rh %s" title="%s · %s/%s 成功"></span>' % (
            "bad" if r.get("failed") else ("warn" if (r.get("stale") or r.get("unverified")) else "good"),
            fmt_ts(r.get("at")), r.get("ok"), r.get("total"))
        for r in runs)
    hist_html = ('<div class="run-hist"><span class="rh-label">最近 %d 次采集</span>%s</div>' % (
        len(runs), hist)) if runs else ""

    def card(s):
        label, cls = CONN_ST.get(s.get("status"), ("状态未知", "unknown"))
        serves = "".join(
            '<a class="serves-a" href="%s">%s</a>' % (esc(x.get("href") or "#"), esc(x.get("label")))
            for x in (s.get("serves") or [])) or '<span class="mono">未声明</span>'
        reasons = s.get("reasons") or []
        r_html = "".join('<p class="conn-alert">%s</p>' % esc(r) for r in reasons)
        meta = []
        if s.get("count_label"):
            meta.append(("已采集", s["count_label"]))
        if s.get("last_success"):
            meta.append(("最近成功", fmt_ts(s["last_success"])))
        if s.get("last_attempt") and s.get("last_attempt") != s.get("last_success"):
            meta.append(("最近尝试", fmt_ts(s["last_attempt"])))
        if s.get("last_data_at"):
            meta.append(("最新数据", fmt_ts(s["last_data_at"])))
        if s.get("fail_streak"):
            meta.append(("连续失败", "%s 次" % s["fail_streak"]))
        meta_html = "".join('<div class="cm"><span>%s</span><b>%s</b></div>' % (esc(k), esc(v))
                            for k, v in meta)
        return """<article class="conn" data-st="%s">
  <div class="conn-head"><h3>%s</h3><span class="tag st-%s">%s</span></div>
  <p class="conn-scope">%s</p>
  <div class="conn-serves"><span class="cs-k">服务于</span>%s</div>
  %s
  <div class="conn-meta">%s</div>
  <details class="adv"><summary>技术诊断</summary>
    <div class="kv"><span>来源 id</span><b>%s</b></div>
    <div class="kv"><span>采集方式</span><b>%s</b></div>
    <div class="kv"><span>诊断</span><b>%s</b></div>
    <p class="note-m">%s</p></details>
</article>""" % (
            esc(s.get("status") or "unknown"), esc(s.get("name")), cls, esc(label),
            esc(s.get("scope") or "—"), serves, r_html, meta_html,
            esc(s.get("id")), esc(s.get("probe") or "—"), esc(s.get("diagnostic") or "—"),
            esc(s.get("note") or ""))

    legend = "".join(
        '<div class="lg"><span class="tag st-%s">%s</span><span>%s</span></div>' % (cls, esc(lab), esc(txt))
        for (lab, cls, txt) in [
            ("采集成功", "done", "已获取最新数据，且具备可校验凭据（提交哈希、生成时间或原文对照）"),
            ("数据过期", "stale", "已读取数据，但落后于上游最新状态，不可作为当前结论"),
            ("待验证", "unver", "已读取原始文本，缺少独立校验依据"),
            ("采集失败", "fail", "执行异常、超时或路径不可读，页面保留上次结果并标明"),
            ("尚未采集", "unknown", "已登记来源，但尚未成功采集或结果为空"),
            ("人工维护 · 未接入", "manual", "无自动化采集器，数据由整理脚本或人工维护落盘"),
        ])

    live_rows = "".join(
        '<li class="row"><span class="row-main">%s</span><span class="row-sub">%s</span>'
        '<span class="row-meta">%s</span></li>'
        % (esc(p["name"]), esc(p["reason"]), esc(fmt_ts(p["last_report_at"])))
        for p in live_plugins
    )
    live_link = ('<a class="link" href="/connections">查看 V2 采集器与报告历史</a>'
                 if show_live_link else "")
    live_section = ('<section><h2>V2 采集器</h2><div class="list-card"><ul class="rows">%s</ul></div></section>'
                    % live_rows if live_rows else "")

    return shell("connections", "系统 / 数据连接", """<section class="page-head"><h1>数据连接</h1>
<p class="lede">数据源接入状态、采集频率与可信度诊断。</p>%s</section>
%s
<section class="card run-card">
  <div class="run-head">%s%s</div>
  <div class="run-stats">%s</div>
  <p class="note-m">导入时的采集记录。实时报告以 V2 采集器为准。</p>
</section>
<h2>已接入 · 自动采集 <span class="h2n">%d</span></h2>
<div class="conns">%s</div>
<h2>未接入 · 人工维护 <span class="h2n">%d</span></h2>
<p class="hint">这些来源没有采集器。它们的数据是人工整理后写进 content/*.json 的，不参与自动同步。</p>
<div class="conns">%s</div>
<h2>状态口径</h2>
<div class="legend">%s</div>""" % (
        live_link, live_section, verdict, hist_html, "".join(
            '<div class="rs"><span>%s</span><b>%s</b></div>' % (esc(k), esc(v))
            for k, v in run_rows),
        len(auto), "".join(card(s) for s in auto) or '<p class="empty">没有登记自动来源</p>',
        len(manual), "".join(card(s) for s in manual) or '<p class="empty">没有登记人工来源</p>',
        legend), page_class="page--wide")


def page_settings(pc, sch, ev, stamp):
    top_cnt = len([p for p in pc["projects"] if not p.get("parent")])
    sub_cnt = len(pc["projects"]) - top_cnt
    proj_cnt_txt = ("%d 个（含 %d 个子项目）" % (top_cnt, sub_cnt)) if sub_cnt else ("%d 个" % top_cnt)
    center = """<section class="page-head"><h1>设置</h1></section>
<h2>外观</h2>
<div class="panel"><div class="kv-block">%s</div></div>
<h2>内容</h2>
<div class="panel">
  <p>项目、想法、待办、决策与日程由 SQLite 保存，可通过 MCP 维护。用量与数据连接支持通过 V2 采集器更新，其他导入资料保留快照。
  各数据源的连通状态、过期告警与采集诊断，见 <a class="link" href="connections.html">数据连接</a>。</p>
  <div class="kv-block">%s</div>
</div>
<h2>系统文档（AI 可读）</h2>
<div class="panel">
  <p><a class="link" href="/discover.html">发现与联想</a> · <a class="link" href="/llms.txt">/llms.txt</a> · <a class="link" href="/llms-full.txt">授权数据详情</a> · MCP 入口 <code>/mcp</code></p>
</div>
<details class="acc"><summary>高级信息</summary>
  <div class="acc-body">
    <div class="kv-block">%s</div>
  </div>
</details>""" % (
        kv([("主题", "跟随系统，右上角 ◐ 可切换")]),
        kv([("项目", proj_cnt_txt),
            ("日程节点", "%d 个" % len(sch.get("items") or [])),
            ("想法", "%d 篇" % len((ev.get("ideas") or {}).get("items") or []))]),
        kv([("存储", "SQLite"),
            ("生成时间", esc(ev.get("generated_at") or stamp))]))
    return shell("settings", "系统 / 设置", center, page_class="page--read")


# ---------------------------------------------------------------- 来信

def _md_para(text):
    """极简 markdown → html：段落 / 小标题 / 列表 / 粗体。够用就好。"""
    out = []
    for block in re.split(r"\n\s*\n", text.strip()):
        b = block.strip()
        if not b:
            continue
        if b.startswith("###"):
            out.append("<h3>%s</h3>" % esc(b.lstrip("#").strip()))
            continue
        if b.startswith("---"):
            out.append("<hr>")
            continue
        lines = [l.strip() for l in b.split("\n") if l.strip()]
        if lines and all(l.startswith(("- ", "* ")) for l in lines):
            out.append("<ul>%s</ul>" % "".join("<li>%s</li>" % esc(l[2:]) for l in lines))
            continue
        para = " ".join(lines)
        para = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc(para))
        out.append("<p>%s</p>" % para)
    return "".join(out)


def page_letters(letters, replies):
    letters = sorted(letters, key=lambda x: (x["num"], x["day"]), reverse=True)
    replies = sorted(replies, key=lambda x: x["day"], reverse=True)

    head = ('<section class="page-head"><h1>来信</h1>'
            '<p class="lede">每周一封信。小雨写给哥哥的，和哥哥写回来的。</p></section>')

    def card(it, cls="card", who=""):
        t = ('<span class="letter-who">%s</span>' % who) if who else ""
        num = ('<span class="letter-num">%s</span>' % it["num"]) if it["num"] else ""
        return ('<article class="%s letter-card">'
                '<div class="letter-head">%s%s<span class="letter-day">%s</span></div>'
                '%s</article>') % (cls, t, num, esc(it["day"]), _md_para(it["body"]))

    body = [head]

    if not letters:
        body.append('<p class="empty">还没有信。第一封会在周日晚上到。</p>')
    for it in letters:
        body.append(card(it, who="小雨"))

    if replies:
        body.append('<h2 class="letter-sep">哥哥写来的</h2>')
        for it in replies:
            title = it["title"]
            body.append(
                '<article class="card letter-card letter-reply">'
                '<div class="letter-head"><span class="letter-who">哥哥</span>'
                '<span class="letter-day">%s</span></div>%s</article>'
                % (esc(it["day"]), _md_para(it["body"]))
            )

    center = "".join(body)
    return shell("letters", "工作空间 / 来信", center, page_class="page--read")

def page_finance(stamp, d):
    """财务页：资产负债 / 收支 / 指标 / 负债计划 / 待办。数据在 content/finance.json。"""
    k = d.get("kpi") or {}

    def table(cols, rows, num_cols=None):
        nc = set(num_cols or [])
        ths = "".join('<th%s>%s</th>' % (' class="num"' if i in nc else '', esc(c)) for i, c in enumerate(cols))
        trs = []
        for r in rows:
            tds = "".join('<td%s>%s</td>' % (' class="num"' if i in nc else '', esc(c)) for i, c in enumerate(r))
            trs.append("<tr>%s</tr>" % tds)
        return '<div class="table-wrap"><table class="dt"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (ths, "".join(trs))

    kpi_grid = '<div class="kpi-grid">%s</div>' % "".join(
        '<div class="kpi-card"><div class="kpi-k">%s</div><div class="kpi-v">%s</div></div>'
        % (esc(x["label"]), esc(x["value"]))
        for x in (k.get("cards") or []))

    assets = table([u"项目", u"金额", u"归类", u"说明"],
                   [[a["name"], a["amount"], a.get("cls", ""), a.get("note", "")] for a in (d.get("assets") or [])], [1])
    liabs = table([u"负债", u"金额", u"说明"],
                  [[a["name"], a["amount"], a.get("note", "")] for a in (d.get("liab") or [])], [1])
    income = table([u"期间", u"项目", u"金额", u"说明"],
                   [[a.get("period", ""), a["name"], a["amount"], a.get("note", "")] for a in (d.get("income") or [])], [2])

    def wall():
        m = d.get("metrics") or []
        tiles = []
        for it in m:
            g = it.get("good", 0)
            tone = "good" if g == 1 else ("bad" if g == -1 else "warn")
            pct = max(3, min(100, int(it.get("pct", 0) or 0)))
            tiles.append(
                '<div class="metric-card" data-tone="%s">'
                '<div class="mc-k">%s</div>'
                '<div class="mc-v">%s</div>'
                '<div class="mbar"><div class="mbar-fill" style="width:%d%%"></div></div>'
                '<div class="mc-n">%s</div></div>'
                % (tone, esc(it.get("name", "")), esc(it.get("value", "")), pct, esc(it.get("note", ""))))
        return '<div class="panel metric-wall"><div class="metric-grid">%s</div></div>' % "".join(tiles)

    wallhtml = wall()
    metrics = table([u"指标", u"数值", u"判定", u"口径"],
                    [[a["name"], a["value"], a.get("judge", ""), a.get("note", "")] for a in (d.get("metrics") or [])], [1])
    loan = table([u"还款时间", u"应还本金", u"应还利息", u"当年合计", u"还款后余额"],
                 [[a["date"], a["principal"], a["interest"], a["total"], a["balance"]] for a in (d.get("loan") or [])], [1, 2, 3, 4])
    todos = "".join('<li class="row"><span class="row-main">%s</span><span class="row-sub">%s</span></li>'
                    % (esc(t["name"]), esc(t.get("note", ""))) for t in (d.get("todos") or []))
    subs_block = ""
    subs = d.get("subs") or {}
    if subs:
        sub_rows = [[x.get("name", ""), x.get("billing", ""), x.get("price", ""), x.get("cny", ""), x.get("note", "")]
                    for x in (subs.get("rows") or [])]
        sub_table = table([u"服务", u"计费", u"原价", u"折合", u"说明"], sub_rows, [3])
        ai_list = "".join(
            '<li class="row"><span class="row-main">%s</span><span class="row-sub">%s · %s</span></li>'
            % (esc(x.get("name", "")), esc(x.get("value", "")), esc(x.get("note", "")))
            for x in (subs.get("ai") or []))
        subs_block = ('<p class="lede">合计 %s · %s</p>%s<ul class="rows">%s</ul>'
                      % (esc(subs.get("monthly_total", "")), esc(subs.get("note", "")), sub_table, ai_list))

    phys = table([u"物品", u"买入日", u"买入价", u"已用月", u"当前估值", u"说明"],
                 [[a["name"], a["date"], a["cost"], a["months"], a["value"], a.get("note", "")]
                  for a in (d.get("physical") or [])], [2, 3, 4])

    center = """
<section class="page-head">
  <h1>%s</h1>
  <p class="lede">%s</p>
  <div class="detail-meta">更新 %s</div>
</section>
%s
%s
<details class="acc" open><summary>资产负债</summary><div class="acc-body">%s</div></details>
<details class="acc"><summary>负债明细</summary><div class="acc-body">%s</div></details>
<details class="acc"><summary>实物资产</summary><div class="acc-body">%s</div></details>
<details class="acc"><summary>收支结构</summary><div class="acc-body">%s</div></details>
<details class="acc"><summary>指标明细</summary><div class="acc-body">%s</div></details>
<details class="acc"><summary>AI 订阅</summary><div class="acc-body">%s</div></details>
<details class="acc"><summary>助学贷款还款计划</summary><div class="acc-body">%s</div></details>
<details class="acc"><summary>待办事项</summary><div class="acc-body"><ul class="rows">%s</ul></div></details>
""" % (esc(u"财务"), esc(d.get("brief") or ""), esc(stamp), kpi_grid, wallhtml,
       assets, liabs, phys, income, metrics, subs_block, loan, todos or '<li class="empty">暂无</li>')
    return shell("finance", u"工作空间 / 财务", center, search=None, page_class="page--wide")



def page_usage(stamp, d, *, live=None, show_engine=False):
    """用量页：今日/近 7 天为主，GitHub 式热图（可点选看明细）+ 每日叠加柱。数据在 content/usage.json。"""
    tot = d.get("totals") or {}
    sources = d.get("sources") or []
    days = d.get("days") or {}
    day_cost = d.get("day_cost") or {}
    models = d.get("models") or []
    agent_models = d.get("agent_models") or []
    pc = d.get("pc_status") or "unknown"
    pc_last = d.get("pc_last_ok") or ""

    PAL = ["#4c8dff", "#f0883e", "#3fb950", "#d2a8ff", "#f778ba",
           "#39c5cf", "#e3b341", "#ff7b72", "#8b949e", "#a5d6ff"]
    KEYCOL = {}
    NAMEOF = {}
    for i, s in enumerate(sources):
        KEYCOL[s.get("key")] = PAL[i % len(PAL)]
        NAMEOF[s.get("key")] = s.get("name") or s.get("key")

    def human(n):
        try:
            n = int(n or 0)
        except (TypeError, ValueError):
            n = 0
        if n >= 100000000:
            return "%.2f 亿" % (n / 100000000.0)
        if n >= 10000:
            return "%.2f 万" % (n / 10000.0)
        return "{:,}".format(n)

    def num(n):
        try:
            return "{:,}".format(int(n or 0))
        except (TypeError, ValueError):
            return "0"

    def money(x):
        try:
            return "$%.2f" % float(x or 0)
        except (TypeError, ValueError):
            return "$0"

    today = datetime.now().date()
    tkey = today.strftime("%Y-%m-%d")
    ykey = (today - timedelta(days=1)).strftime("%Y-%m-%d")

    def day_tokens(k):
        return int(((days.get(k) or {}).get("total")) or 0)

    t_tok, y_tok = day_tokens(tkey), day_tokens(ykey)
    t_cost = float(day_cost.get(tkey) or 0)
    y_cost = float(day_cost.get(ykey) or 0)

    last7 = [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
    w7 = sum(day_tokens(k) for k in last7)
    w7c = sum(float(day_cost.get(k) or 0) for k in last7)
    active7 = len([k for k in last7 if day_tokens(k) > 0])
    active = len([k for k in days if day_tokens(k) > 0]) or 1

    # 与昨天对比
    def delta(now_v, prev_v):
        if prev_v <= 0:
            return ("新增", "up") if now_v > 0 else ("—", "flat")
        r = 100.0 * (now_v - prev_v) / prev_v
        if r >= 0:
            return ("↑ %.0f%%" % r, "up")
        return ("↓ %.0f%%" % abs(r), "down")

    dt_txt, dt_cls = delta(t_tok, y_tok)

    # ---------- 数字墙：今日在前 ----------
    tiles = [
        (u"今日", human(t_tok), dt_txt, dt_cls, money(t_cost) + u" · 对比昨日 " + human(y_tok)),
        (u"昨日", human(y_tok), "", "", money(y_cost)),
        (u"近 7 天", human(w7), "", "", money(w7c) + u" · %d 天有使用" % active7),
        (u"累计", human(tot.get("tokens")), "", "", money(tot.get("cost")) + u" · %d 个活跃日" % active),
        (u"日均", human(int(tot.get("tokens") or 0) / active if active else 0), "", "",
         u"累计 ÷ 有使用的天数"),
    ]
    wall_items = []
    for name, val, dtx, dcls, note in tiles:
        badge = ('<span class="delta %s">%s</span>' % (dcls, esc(dtx))) if dtx else ""
        wall_items.append(
            '<div class="kpi-card"><div class="kpi-k">%s</div>'
            '<div class="kpi-v">%s%s</div><div class="kpi-n">%s</div></div>'
            % (esc(name), esc(val), badge, esc(note)))
    wall = '<div class="kpi-grid kpi-grid--5">%s</div>' % "".join(wall_items)

    # ---------- 今日进度条 ----------
    avg7 = (w7 / 7.0) if w7 else 0
    pct_today = int(min(100, round(100.0 * t_tok / avg7))) if avg7 else 0
    bar_tone = "good" if pct_today < 90 else ("warn" if pct_today < 130 else "bad")
    prog = ('<div class="panel usage-pace">'
            '<div class="pace-head">'
            u'<span>今天已用 <b>%s</b> tokens</span>'
            u'<span>近 7 天日均 %s</span></div>'
            '<div class="mbar mbar--lg"><div class="mbar-fill" data-tone="%s" style="width:%d%%"></div></div>'
            '<div class="pace-foot">'
            u'相当于日均的 %d%%%s</div></div>'
            % (human(t_tok), human(int(avg7)), bar_tone, pct_today, pct_today,
               u" · 高于 7 日均值" if pct_today >= 130 else (u"" if pct_today >= 90 else u" · 低于 7 日均值")))

    # ---------- 热图（可点选，不靠悬停） ----------
    vals = sorted([day_tokens(k) for k in days if day_tokens(k) > 0])
    if vals:
        q1 = vals[int(len(vals) * 0.25)]
        q2 = vals[int(len(vals) * 0.55)]
        q3 = vals[int(len(vals) * 0.85)]
    else:
        q1 = q2 = q3 = 1

    def level(v):
        if v <= 0:
            return 0
        if v >= q3:
            return 4
        if v >= q2:
            return 3
        if v >= q1:
            return 2
        return 1

    end = today
    start = end - timedelta(days=end.weekday() % 7)
    start = start - timedelta(days=25 * 7)
    cells = []
    cur = start
    while cur <= end:
        s = cur.strftime("%Y-%m-%d")
        slot = days.get(s) or {}
        v = int(slot.get("total") or 0)
        byd = slot.get("byd") or {}
        detail = u"%s · %s tokens · %s" % (s, num(v), money(day_cost.get(s) or 0))
        if byd:
            parts = sorted(byd.items(), key=lambda x: -x[1])[:5]
            detail += u" ｜ " + u" · ".join(
                u"%s %s" % (NAMEOF.get(k, k), human(n)) for k, n in parts)
        else:
            detail += u" ｜ 无记录"
        cells.append('<i data-lv="%d" data-day="%s" data-detail="%s" title="%s"></i>'
                     % (level(v), esc(s), esc(detail), esc(detail)))
        cur = cur + timedelta(days=1)
    heat = '<div class="heat-wrap"><div id="heat" class="heat">%s</div></div>' % "".join(cells)
    legend = ('<div class="heat-legend"><span>少</span>'
              + "".join('<i data-lv="%d"></i>' % lv for lv in range(5))
              + u'<span>多</span></div>')
    detail_bar = '<div id="day-detail" class="heat-detail">&nbsp;</div>'
    heat_block = ('<div class="panel viz-card">'
                  '<div class="viz-head">'
                  u'<strong>每日用量 · 近 26 周</strong>'
                  u'<span class="note-m">点格子看当天明细</span></div>'
                  + heat + legend + detail_bar + "</div>")

    # ---------- 最近 14 天叠加柱 ----------
    recent = [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(13, -1, -1)]
    maxv = max([day_tokens(k) for k in recent] or [1]) or 1
    bars = ""
    for k in recent:
        slot = days.get(k) or {}
        byd = slot.get("byd") or {}
        segs = ""
        for key, n in sorted(byd.items(), key=lambda x: -x[1]):
            h = max(1.5, 100.0 * float(n) / maxv)
            segs += ('<i title="%s" style="height:%.1f%%;background:%s"></i>'
                     % (esc(u"%s %s" % (NAMEOF.get(key, key), human(n))), h, KEYCOL.get(key, "#666")))
        bars += '<div class="bar-col">%s</div>' % segs
    axis = "".join('<span>%s</span>' % esc(k[5:]) for k in recent)
    keys = "".join('<span class="bar-key"><i style="background:%s"></i>%s</span>'
                   % (KEYCOL.get(s.get("key"), "#666"), esc(s.get("name") or s.get("key")))
                   for s in sources)
    totals_row = "".join('<span>%s</span>' % esc(human(day_tokens(k)) if day_tokens(k) else "") for k in recent)
    bar_block = ('<div class="panel viz-card">'
                 '<div class="viz-head">'
                 u'<strong>最近 14 天 · 按工具叠加</strong></div>'
                 '<div class="bar-chart-wrap">'
                 '<div class="bar-cols">' + bars + "</div>"
                 + '<div class="bar-axis">' + axis + "</div>"
                 + '<div class="bar-totals">' + totals_row + "</div></div>"
                 + '<div class="bar-keys">' + keys + "</div></div>")

    # ---------- 各工具（今日 / 7 天 / 累计） ----------
    rows = ""
    for s in sources:
        key = s.get("key")
        t_today = int(((days.get(tkey) or {}).get("byd") or {}).get(key) or 0)
        t_w7 = sum(int(((days.get(k) or {}).get("byd") or {}).get(key) or 0) for k in last7)
        t_all = int(s.get("tokens") or 0) or 1
        cache_pct = int(round(100.0 * int(s.get("cache") or 0) / t_all))
        share_pct = max(1, int(round(100.0 * t_all / (int(tot.get("tokens") or 0) or 1))))
        rows += ('<tr><td class="nowrap"><i class="dot-sq" style="background:%s"></i>%s</td>'
                 '<td class="num">%s</td>'
                 '<td class="num">%s</td>'
                 '<td class="num dim">%s</td>'
                 '<td class="num dim">%s</td>'
                 '<td class="num dim">%s <span class="pct-sub">%d%%</span></td>'
                 '<td class="num">%s</td>'
                 '<td class="bar-cell"><div class="mbar mbar--sm"><div class="mbar-fill" style="width:%d%%;background:%s"></div></div></td></tr>'
                 % (KEYCOL.get(key, "#666"), esc(s.get("name") or key), human(t_today), human(t_w7),
                    human(s.get("input")), human(s.get("output")), human(s.get("cache")), cache_pct,
                    money(s.get("cost")), share_pct, KEYCOL.get(key, "#666")))
    agent_tbl = ('<div class="table-wrap"><table class="dt"><thead><tr>'
                 u'<th>工具</th>'
                 u'<th class="num">今日</th>'
                 u'<th class="num">近 7 天</th>'
                 u'<th class="num">输入</th>'
                 u'<th class="num">输出</th>'
                 u'<th class="num">缓存读</th>'
                 u'<th class="num">成本</th>'
                 u'<th>占比</th></tr></thead><tbody>'
                 + rows + "</tbody></table></div>")

    # ---------- 模型明细（按工具分组，标出未定价） ----------
    mrows = ""
    for am in agent_models:
        key = am.get("key")
        for j, m in enumerate((am.get("models") or [])[:8]):
            c0 = float(m.get("cost") or 0)
            badge = u'<span class="tag st-unknown">未定价</span>' if c0 == 0 else ""
            dot = '<i class="dot-sq" style="background:%s"></i>' % KEYCOL.get(key, "#666") if j == 0 else ""
            mrows += ('<tr><td class="nowrap">%s%s</td>'
                      '<td>%s %s</td>'
                      '<td class="num">%s</td>'
                      '<td class="num">%s</td></tr>'
                      % (dot, esc(NAMEOF.get(key, key)) if j == 0 else "",
                         esc(m.get("name")), badge, human(m.get("tokens")), money(m.get("cost"))))
    if not mrows:
        for m in models[:12]:
            mrows += ('<tr><td>—</td><td>%s</td><td class="num">%s</td><td class="num">%s</td></tr>'
                      % (esc(m.get("name")), human(m.get("tokens")), money(m.get("cost"))))
    model_tbl = ('<div class="table-wrap"><table class="dt"><thead><tr>'
                 u'<th>工具</th>'
                 u'<th>模型</th>'
                 u'<th class="num">Token</th>'
                 u'<th class="num">成本</th></tr></thead><tbody>'
                 + mrows + "</tbody></table></div>")

    fresh_note = ""
    if pc not in ("ok", "cached"):
        fresh_note = ('<div class="alert-banner">'
                      u'电脑数据未更新：最近一次成功采集 %s。图上电脑部分可能是旧数据。</div>' % esc(pc_last or u"未知"))
    notes = d.get("notes") or []
    if notes:
        fresh_note += '<p class="note-m">%s</p>' % esc(u" · ".join(notes))

    engine_link = ('<a class="link" href="/usage">打开 V2 标准用量页</a>' if show_engine else "")
    if live:
        health = esc(live["reason"])
        if live.get("retained_snapshot"):
            health += " · 正在显示上次可用快照"
        fresh_note = '<p class="note-m" role="status">%s</p>' % health + fresh_note

    js = """
<script>
(function(){
  var cells = [].slice.call(document.querySelectorAll('#heat i'));
  var out = document.getElementById('day-detail');
  function show(el){
    cells.forEach(function(c){ c.classList.remove('sel'); });
    el.classList.add('sel');
    out.textContent = el.getAttribute('data-detail');
  }
  cells.forEach(function(c){
    c.addEventListener('click', function(){ show(c); });
  });
  if (cells.length) {
    var t = new Date();
    var s = t.getFullYear() + '-' + ('0'+(t.getMonth()+1)).slice(-2) + '-' + ('0'+t.getDate()).slice(-2);
    var hit = cells.filter(function(c){ return c.getAttribute('data-day') === s; })[0];
    show(hit || cells[cells.length-1]);
  }
})();
</script>
"""

    center = """
<section class="page-head">
  <h1>%s</h1>
  <p class="lede">%s</p>
  <div class="detail-meta">更新 %s · 电脑采集 %s</div>
  %s
</section>
%s
%s
%s
%s
%s
<details class="acc" open><summary>各工具今日 / 近 7 天</summary><div class="acc-body">%s</div></details>
<details class="acc" open><summary>模型消耗明细</summary><div class="acc-body">%s</div></details>
<details class="acc"><summary>口径说明</summary>
<div class="acc-body"><p class="note-m">
数据来自 <code>ccusage</code> 读取各工具本地的会话日志（只读，每小时一次）。<br>
· <b>token</b> = 输入（未命中缓存）+ 输出 + 缓存读；缓存读单价通常是输入价的 1/8~1/10，所以「缓存读」占比高但计费占比低；缓存命中的部分按日志原值累加，所以远大于对话框里看到的字数。<br>
· <b>成本</b> = 按模型公开价格估算。标「未定价」的是 ccusage 查不到公开单价的模型（Kimi for Coding、GLM、MiniMax 免费额度等订阅制），显示 $0 <b>不代表无实际支出</b>，只是没有可换算的单价。<br>
· 云端（Hermes）与电脑（Codex / Antigravity / ZCode / DeepSeek Harness / Kimi）分开采集后合并。
</p></div></details>
%s
""" % (esc(u"用量"), esc(d.get("brief") or u"各 AI 工具与模型的 Token 消耗及成本统计。"),
       esc(stamp), esc(u"缓存中" if pc == "cached" else (u"成功" if pc == "ok" else u"未取到")),
       engine_link, fresh_note, wall, prog, heat_block, bar_block, agent_tbl, model_tbl, js)
    return shell("usage", u"工作空间 / 用量", center, search=None, page_class="page--wide")
