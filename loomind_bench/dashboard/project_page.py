#!/usr/bin/env python3
"""项目工作空间视图：头部 + 二级导航 + 模块化概况。被 build.py 调用。"""
from urllib.parse import quote

from . import proof as proofmod

STATUS_CLS = {"未实现": "todo", "部分实现": "part", "已有代码实现": "code",
              "已测试验证": "tested", "已交付": "done", "待核实": "unknown",
              "未解决": "todo", "未开始": "todo", "已解决": "done", "已规避": "tested"}
STATUS_ORDER = ["已交付", "已测试验证", "已有代码实现", "部分实现", "未实现", "待核实"]


def esc(s):
    from html import escape
    return escape("" if s is None else str(s), quote=True)


def shorten(s, n):
    s = (" " if not s else str(s))
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n - 1] + "…"


def D(s):
    from datetime import date
    y, m, d = str(s).split("-")[:3]
    return date(int(y), int(m), int(d))


def days_to(s):
    try:
        from datetime import date
        return (D(s) - date.today()).days
    except Exception:
        return None


def rel_day(s):
    try:
        from datetime import date
        n = (date.today() - D(s)).days
    except Exception:
        return s
    return "今天" if n == 0 else ("昨天" if n == 1 else "%d月%d日" % (D(s).month, D(s).day))


def status_tag(s):
    return '<span class="tag st-%s">%s</span>' % (STATUS_CLS.get(s, "unknown"), esc(s))


def group_commits(commits, internal=False):
    """按日期聚合提交 → [(date, summary, raw_items)]"""
    by = {}
    for c in commits:
        by.setdefault(c["d"], []).append(c)
    out = []
    for d in sorted(by, reverse=True):
        items = by[d]
        if internal:
            summary = "内部提交 %d 次（细节不公开）" % len(items)
            raw = ""
        else:
            texts = []
            for i in items[:2]:
                t = i["s"]
                for pre in ("feat", "fix", "chore", "docs", "refactor", "test"):
                    if t.lower().startswith(pre):
                        t = t.split(":", 1)[-1].strip() or t
                        break
                texts.append(shorten(t, 44))
            summary = "；".join(texts) + (" 等 %d 项" % len(items) if len(items) > 2 else "")
            raw = "".join('<div class="tl-item"><span class="tl-h">%s</span><span class="tl-t">%s</span></div>'
                          % (esc(i["h"]), esc(i["s"])) for i in items)
        out.append((d, summary, raw))
    return out


def render_project(p, r, ev, details, decs, actions, shell, types=None, children=None, parent_proj=None):
    slug = p["slug"]
    pctx = {"ev": ev, "decs": decs}
    internal_p = (r.get("visibility") == "internal")

    def pf(refs, label="查看判断依据"):
        """只有真的挂上了材料才渲染——没有关联就不宣称有依据。"""
        return proofmod.render(refs, pctx, label)

    d = details or {}
    internal = (r.get("visibility") == "internal")
    deadline = p.get("deadline") or d.get("deadline")
    dl = days_to(deadline) if deadline else None
    commits = r.get("commits") or []
    groups = group_commits(commits, internal)
    blocks0 = d.get("blocks") or {}
    comps = d.get("components") or []
    if not comps:
        for _b in blocks0.values():
            if _b.get("kind") == "items" and _b.get("items"):
                comps = _b["items"]
                break
    issues = d.get("issues") or []
    resources = d.get("resources") or []
    nexts = d.get("next") or ([p["next"]] if p.get("next") else [])
    def _rel(x):
        proj = (x.get("project") or "").strip()
        if not proj:
            return False
        return proj in p["name"] or p["name"].split(" · ")[0] in proj

    related_dec = [x for x in (decs or []) if _rel(x)]
    related_act = [x for x in (actions or []) if _rel({"project": x.get("project")})]

    tabs, panels = [], []

    def add_tab(tid, label, html):
        tabs.append((tid, label))
        panels.append('<section class="tab-panel" id="tab-%s">%s</section>' % (tid, html))

    # ── 概况 ──
    # 分组聚合（功能模块卡片）
    def agg(items):
        sts = [i.get("status") for i in items]
        impl = ("已交付", "已测试验证", "已有代码实现")
        if sts and all(s in impl for s in sts):
            return "已有实现", "done"
        if sts and all(s == "未实现" for s in sts):
            return "待推进", "todo"
        if any(s in impl for s in sts):
            return "部分实现", "part"
        return "待推进", "todo"

    grp_order, grp_map = [], {}
    for c in comps:
        g = c.get("group") or "其他"
        if g not in grp_map:
            grp_map[g] = []
            grp_order.append(g)
        grp_map[g].append(c)

    mods = ""
    for g in grp_order:
        label, cls = agg(grp_map[g])
        names = "、".join(shorten(x["name"].split(" · ")[-1], 8) for x in grp_map[g][:3])
        mods += ('<div class="mod"><div class="mod-t">%s</div>'
                 '<div class="mod-s"><span class="tag st-%s">%s</span></div>'
                 '<div class="mod-n">%s</div></div>' % (esc(g), cls, esc(label), esc(names)))

    due_side = ""
    if deadline:
        due_side = ('<div class="ov-hero-side"><span class="hf-due-lbl">距离交付</span>'
                    '<b class="hf-days">%s<small>天</small></b>'
                    '<span class="hf-date">%s</span></div>'
                    % (dl if dl is not None else "—", esc(deadline.replace("-", "."))))

    act_items = [x for x in related_act if (x.get("title") or "") not in nexts]
    check_lines = ['<li><span class="box"></span>%s</li>' % esc(x) for x in nexts]
    for x in act_items:
        check_lines.append('<li><span class="box"></span>%s<span class="why">%s</span></li>' % (
            esc(x.get("title")), esc(shorten(x.get("why") or "", 40))))
    checks = "".join(check_lines) or '<li class="empty">暂无</li>'
    dec_items = []
    for x in related_dec:
        dec_items.append((x["question"], x.get("evidence")))
    for i in issues:
        if len(dec_items) >= 2:
            break
        dec_items.append((i["title"], i.get("detail")))
    dec_block = "".join('<div class="dec"><div class="dec-t">%s</div>'
                        '<div class="dec-s">%s</div></div>' % (esc(a), esc(shorten(b, 46)))
                        for a, b in dec_items[:2])

    prog = d.get("progress") or []
    if prog:
        recent = "".join('<li><span class="rd">%s</span>%s%s</li>' % (
            rel_day(x["date"]), esc(x["text"]), pf(x.get("refs"))) for x in prog[-4:])
    else:
        recent = "".join('<li><span class="rd">%s</span>%s</li>' % (rel_day(g[0]), esc(g[1]))
                         for g in groups[:4])
    recent = recent or '<li class="empty">暂无</li>'

    ev_rows = []
    for res in (d.get("resources") or [])[:4]:
        ev_rows.append('<li class="row"><span class="row-main">%s</span>'
                       '<span class="row-meta">%s</span></li>' % (
                           esc(res["name"]), esc(res.get("path") or res.get("kind") or "")))
    if commits and not internal:
        ev_rows.append('<li class="row"><span class="row-main">提交记录</span>'
                       '<span class="row-meta">%d 条（最近 %s）</span></li>' % (
                           len(commits), esc(commits[0]["d"])))
    if internal:
        ev_rows.append('<li class="row"><span class="row-main">公司项目</span>'
                       '<span class="row-meta">细节不在公网展示</span></li>')
    evid_html = "".join(ev_rows) or '<li class="row">暂无材料</li>'

    sub_html = ""
    if children:
        evp = ev.get("projects") or {}
        sub_cards = []
        for ch in children:
            cr = evp.get(ch["slug"], {})
            c_cls = "hot" if ch.get("main") else ("warn" if ch.get("status") == "限期" else ("doing" if ch.get("status") in ("进行", "收尾") else ""))
            c_meta = [ch.get("domain") or ("代码" if ch.get("kind") == "code" else "文档")]
            if cr.get("last_date"):
                c_meta.append("最近 %s" % cr["last_date"])
            sub_cards.append("""<a class="card sub-card" href="%s.html">
  <div class="card-head"><h3>%s</h3><span class="st %s">%s</span></div>
  <p class="card-body">%s</p>
  <div class="card-foot"><span class="m">%s</span><span class="nx">详情 →</span></div>
</a>""" % (
                quote(ch["slug"]), esc(ch["name"]), c_cls, esc(ch.get("status")),
                esc(shorten(ch.get("what") or ch.get("doing"), 88)),
                esc(" · ".join(c_meta))))
        sub_cls = "sub-grid sub-grid--2" if len(children) <= 2 else "sub-grid"
        sub_html = ('<div class="sechead"><h2>子项目 <span class="h2n">%d</span></h2></div>'
                    '<div class="%s">%s</div>') % (len(children), sub_cls, "".join(sub_cards))

    brief_proof = pf(d.get("brief_refs"), "查看判断依据")
    brief_note = ("基于项目文件与自动化采集结果整理" if brief_proof
                  else "基于现有信息整理，暂未关联原始证据")
    brief_html = """<div class="card ov-hero%s">
  <div class="ov-hero-main">
    <div class="card-head"><h3>当前项目简报</h3></div>
    <p class="card-body">%s</p>
    <p class="note-m">%s</p>
    %s
    <details class="adv"><summary>项目资料</summary>
      <ul class="rows small">%s</ul></details>
  </div>
  %s
</div>
%s
<div class="sechead"><h2>功能模块</h2><a class="link" href="#content">完整功能清单 →</a></div>
<div class="mods">%s</div>
<div class="ov-two">
  <div class="card"><div class="card-head"><h3>下一步行动</h3></div><ul class="checks">%s</ul></div>
  <div class="card"><div class="card-head"><h3>问题与待决策</h3></div>%s</div>
</div>
<div class="sechead"><h2>最近进展</h2><a class="link" href="#history">查看历史 →</a></div>
<div class="list-card"><ul class="recent">%s</ul></div>""" % (
        " ov-hero--split" if due_side else "",
        esc(d.get("brief") or p.get("what") or p.get("doing")), esc(brief_note), brief_proof, evid_html,
        due_side, sub_html, mods or '<p class="empty">暂无模块拆分</p>',
        checks, dec_block or '<p class="empty">没有待决事项</p>', recent)

    add_tab("overview", "项目概况", brief_html)



    # ── 功能与内容（按项目类型渲染块）──
    blocks = d.get("blocks") or {}
    tpl = ((types or {}).get(d.get("type") or "") or {})
    names = tpl.get("blocks") or []
    fwmap = {f["name"]: f for f in (ev.get("firmwares") or [])}
    cimap = ((ev.get("ci") or {}).get("projects") or {})

    def items_html(items):
        if any(i.get("group") for i in items):
            order, buckets = [], {}
            for i in items:
                g = i.get("group") or "其他"
                if g not in buckets:
                    buckets[g] = []
                    order.append(g)
                buckets[g].append(i)
            out = []
            for g in order:
                rows = "".join(
                    '<li class="row row--block"><div class="row-head">'
                    '<span class="row-main">%s</span>%s</div>'
                    '<p class="row-sub">%s</p>%s</li>' % (
                        esc(x["name"].split(" · ")[-1]), status_tag(x.get("status")),
                        esc(x.get("note") or ""),
                        ('<p class="row-ev">依据：%s</p>' % esc(x.get("evidence")))
                        if x.get("evidence") else "")
                    for x in buckets[g])
                out.append('<div class="grp"><div class="grp-h">%s<span>%d</span></div>'
                           '<ul class="rows">%s</ul></div>' % (esc(g), len(buckets[g]), rows))
            return "".join(out)
        return "".join(
            '<li class="row row--block"><div class="row-head"><span class="row-main">%s</span>%s</div>'
            '<p class="row-sub">%s</p>%s</li>' % (
                esc(i["name"]), status_tag(i.get("status")), esc(i.get("note") or ""),
                ('<p class="row-ev">依据：%s</p>' % esc(i.get("evidence"))) if i.get("evidence") else "")
            for i in items)

    def block_html(name, b):
        kind = b.get("kind") or "text"
        if kind == "text":
            return '<div class="card"><div class="card-head"><h3>%s</h3></div>'                    '<p class="card-body">%s</p></div>' % (esc(name), esc(b.get("body") or ""))
        if kind == "summary":
            return '<div class="card"><div class="card-head"><h3>%s</h3></div>'                    '<p class="card-body">%s</p></div>' % (esc(name), esc(b.get("body") or ""))
        if kind == "items":
            return '<div class="card"><div class="card-head"><h3>%s</h3>'                    '<span class="cnt">%d 项</span></div><ul class="rows">%s</ul></div>' % (
                       esc(name), len(b.get("items") or []), items_html(b.get("items") or []))
        if kind == "firmware":
            rows, fw_refs = [], []
            for fn, fw in fwmap.items():
                v = fw.get("version")
                rec = cimap.get(fn) or {}
                ci_v = rec.get("fw_version")
                smoke = (rec.get("smoke") or {}).get("verdict")
                if v:
                    fw_refs.append("fw:" + fn)
                if not v:
                    state_txt = '<span class="tag st-unknown">文件缺失</span>'
                elif ci_v and v != ci_v:
                    state_txt = ('<span class="tag st-stale"> CI 记录的是 %s</span>'
                                 % esc(ci_v))
                elif ci_v:
                    state_txt = '<span class="tag st-done">CI 已记录此版本</span>'
                else:
                    state_txt = '<span class="tag st-unver">CI 无此版本记录</span>'
                if smoke:
                    state_txt += ' <span class="mono">smoke %s</span>' % esc(smoke)
                rows.append('<li class="row"><span class="row-main">%s</span>'
                            '<span class="row-sub mono">%s</span>'
                            '<span class="row-meta">%s</span></li>' % (
                                esc(fn), esc(v or "—"), state_txt))
            return ('<div class="card"><div class="card-head"><h3>%s</h3>'
                    '<span class="cnt">%d 个</span></div><ul class="rows">%s</ul>%s'
                    '<p class="note-m">版本号取自各固件目录的 version.txt；「CI 记录」是报告里最后一次构建的版本，'
                    '两者不一致说明报告早于当前代码。</p></div>') % (
                       esc(name), len(rows), "".join(rows) or '<li class="row">无数据</li>',
                       pf(fw_refs, "查看版本来源"))
        if kind == "ci":
            ci_doc = ev.get("ci") or {}
            gen = ci_doc.get("generated_at")
            stale_run = [x for x in (ev.get("sources") or [])
                         if x.get("id") == "ci" and x.get("status") == "stale"]
            rows, ci_refs = [], []
            for k, v in cimap.items():
                ci_refs.append("ci:" + k)
                smoke = (v.get("smoke") or {}).get("verdict")
                passed = (v.get("ok") is True) or (str(smoke).upper() == "PASS")
                failed_stage = (v.get("boot_failed_stages") or [])
                rows.append('<li class="row row--block"><div class="row-head">'
                            '<span class="row-main">%s</span>%s</div>'
                            '<p class="row-sub mono">%s · %.2f MB · %s · %s</p>%s</li>' % (
                                esc(k),
                                '<span class="tag st-%s">%s</span>' % (
                                    "done" if passed else "todo", "通过" if passed else "未通过"),
                                esc(v.get("fw_version") or "版本未知"),
                                (v.get("build") or {}).get("image_bytes", 0) / 1048576 or 0,
                                esc(((v.get("build") or {}).get("sha256") or "")[:12]),
                                esc(str((v.get("build") or {}).get("time") or "")[:16]),
                                ('<p class="row-ev">启动阶段未到达：%s（模拟器环境，不等于功能失败）</p>'
                                 % esc("、".join(failed_stage))) if failed_stage else ""))
            head_tag = ""
            if stale_run:
                head_tag = '<span class="tag st-stale" style="margin-left:8px">数据过期</span>'
            note = ""
            if stale_run:
                note = '<p class="conn-alert">%s</p>' % esc((stale_run[0].get("reasons") or [""])[0])
            return ('<div class="card"><div class="card-head"><h3>%s</h3>%s</div>'
                    '<p class="note-m">报告生成于 %s；这里只读报告，不触发构建。</p>%s'
                    '<ul class="rows">%s</ul>%s</div>') % (
                       esc(name), head_tag, esc(str(gen or "未知")[:16]), note,
                       "".join(rows) or '<li class="row">还没有 CI 记录</li>',
                       pf(ci_refs, "查看 CI 原始记录"))
        if kind == "posts":
            posts = [c for c in commits if "post" in c["s"].lower() or "article" in c["s"].lower()]
            rows = "".join('<li class="row"><span class="row-main">%s</span>'
                           '<span class="row-meta">%s</span></li>' % (
                               esc(shorten(c["s"].split(":", 1)[-1].strip(), 52)), c["d"])
                           for c in posts[:6])
            return '<div class="card"><div class="card-head"><h3>%s</h3></div>'                    '<ul class="rows">%s</ul></div>' % (
                       esc(name), rows or '<li class="row">仓库里还没有文章提交</li>')
        return ""

    rendered = [block_html(n, blocks[n]) for n in names if n in blocks]
    if rendered:
        extra = ""
        if tpl.get("label"):
            extra = '<p class="note-m">按「%s」的内容模块组织。</p>' % esc(tpl["label"])
        add_tab("content", "功能模块", extra + '<div class="grid-blocks">%s</div>' % "".join(rendered))

    # ── 问题与决策 ──
    if issues or related_dec:
        body = ""
        if issues:
            def issue_card(i):
                ev_txt = ('<p class="row-ev">已核对的材料 · %s</p>' % esc(i["evidence"])) \
                    if i.get("evidence") else ""
                return ('<div class="card issue-card"><div class="card-head">%s<h3>%s</h3></div>'
                        '<p class="card-body">%s</p>%s%s</div>' % (
                            status_tag(i.get("status")), esc(i["title"]), esc(i.get("detail") or ""),
                            ev_txt, pf(i.get("refs"), "查看判断依据")))
            body += '<h2>已知问题</h2>' + "".join(issue_card(i) for i in issues)
        if related_dec:
            body += '<h2>待决事项</h2>' + "".join(
                '<div class="card issue-card"><div class="card-head"><h3>%s</h3></div>'
                '<p class="card-body">%s</p>%s%s</div>' % (
                    esc(x["question"]), esc(x.get("evidence") or ""),
                    ('<ul class="opts">%s</ul>' % "".join("<li>%s</li>" % esc(o)
                                                          for o in (x.get("options") or []))),
                    ('<p class="note-m">影响：%s</p>' % esc(x.get("impact"))) if x.get("impact") else "")
                for x in related_dec)
        add_tab("issues", "问题与决策", body)

    # ── 项目资料 ──
    if resources or (r.get("is_repo") and not internal):
        rows = "".join('<li class="row"><span class="row-main">%s</span><span class="row-meta">%s</span></li>'
                       % (esc(x["name"]), esc(x.get("path") or x.get("kind") or "")) for x in resources)
        repo = ""
        if r.get("is_repo") and not internal:
            remote = r.get("remote") or ""
            link = ""
            if remote.startswith("git@"):
                link = "https://" + remote[4:].replace(":", "/", 1).replace(".git", "")
            elif remote.startswith("http"):
                link = remote.replace(".git", "")
            repo = ('<h2>仓库</h2><div class="kv-block">'
                    '<div class="kv"><span>远程</span><b>%s</b></div>'
                    '<div class="kv"><span>分支</span><b>%s</b></div>'
                    '<div class="kv"><span>本地</span><b class="mono">%s</b></div></div>' % (
                        ('<a href="%s" target="_blank" rel="noopener">%s</a>' % (esc(link), esc(remote))) if link
                        else '<span class="muted">未配置远程仓库</span>',
                        esc(r.get("branch") or "—"), esc(r.get("path"))))
        add_tab("resources", "项目资料", '<div class="list-card"><ul class="rows">%s</ul></div>%s' % (rows or '<li class="row">暂无</li>', repo))

    # ── 历史记录 ──
    if groups:
        hist = "".join('<div class="hist"><div class="hist-d">%s</div><div class="hist-b">'
                       '<p class="hist-s">%s</p>%s</div></div>' % (
                           esc(rel_day(g[0])), esc(g[1]),
                           ('<details class="adv"><summary>原始提交</summary>%s</details>' % g[2]) if g[2] else "")
                       for g in groups)
        if not internal and r.get("graph"):
            hist += ('<details class="adv"><summary>提交树</summary><pre class="tree">%s</pre></details>'
                     % esc(r["graph"]))
        add_tab("history", "历史记录", '<div class="list-card">%s</div>' % hist)

    # 组装（固定顺序：目标与进展 → 功能与内容 → 行动事项 → 问题与决策 → 关联资料 → 历史记录）
    ORDER = ["overview", "content", "issues", "resources", "history"]
    pairs = list(zip(tabs, panels))
    pairs.sort(key=lambda x: ORDER.index(x[0][0]) if x[0][0] in ORDER else 99)
    tabs = [x[0] for x in pairs]
    panels = [x[1] for x in pairs]

    tabbar = "".join('<button class="tab%s" data-tab="%s">%s</button>'
                     % (" on" if i == 0 else "", tid, label) for i, (tid, label) in enumerate(tabs))
    back_link = ('<a class="back" href="%s.html">← 返回 %s</a>' % (
        quote(parent_proj["slug"]), esc(parent_proj["name"]))
    ) if parent_proj else '<a class="back" href="../projects.html">← 项目</a>'
    st_cls = "hot" if p.get("main") else ("warn" if p.get("status") == "限期" else {"进行": "doing", "收尾": "doing"}.get(p.get("status"), ""))
    pills = ['<span class="meta-chip">%s</span>' % esc(p.get("domain") or ("代码" if p.get("kind") == "code" else "文档"))]
    if tpl.get("label"):
        pills.append('<span class="meta-chip">%s</span>' % esc(tpl["label"]))
    if deadline:
        pills.append('<span class="meta-chip">截止 %s</span>' % esc(deadline))
    if r.get("last_date"):
        pills.append('<span class="meta-chip">更新 %s</span>' % esc(r["last_date"]))
    if internal:
        pills.append('<span class="badge-int">内部项目</span>')
    if children:
        pills.append('<span class="badge-sub">含 %d 个子项目</span>' % len(children))

    header = """%s
<header class="p-hero">
  <div class="p-title"><h1>%s</h1><span class="st %s">%s</span></div>
  <div class="p-pills">%s</div>
  <p class="p-goal">%s</p>
</header>""" % (
        back_link,
        esc(p["name"]),
        st_cls, esc(p.get("status")),
        "".join(pills),
        esc(d.get("goal") or p.get("what") or ""))

    body = header + '<div class="tabs">%s</div>%s' % (tabbar, "".join(panels))
    body += """
<script>
(function(){
  var btns=document.querySelectorAll('.tab'),panels=document.querySelectorAll('.tab-panel');
  function show(id){
    for(var i=0;i<btns.length;i++)btns[i].className='tab'+(btns[i].getAttribute('data-tab')===id?' on':'');
    for(var j=0;j<panels.length;j++)panels[j].style.display=(panels[j].id==='tab-'+id)?'':'none';
  }
  for(var i=0;i<btns.length;i++)btns[i].onclick=function(){show(this.getAttribute('data-tab'))};
  var h=location.hash.replace('#','');
  show(h && document.getElementById('tab-'+h)?h:'overview');
})();
</script>"""
    crumb = ("项目 / %s / %s" % (parent_proj["name"], p["name"])) if parent_proj else ("项目 / " + p["name"])
    return shell("projects", crumb, body, prefix="../", page_class="page--wide")
