#!/usr/bin/env python3
"""证据引用：把「结论」接到「具体材料」上。

结论（项目状态、进展、判断、拍板理由）都写在 content/*.json 里，是人工整理的。
它凭什么成立？靠 refs 指向采集到的原始材料：

    git:<slug>@<hash>      某次提交
    git:<slug>#status      仓库状态快照（分支/未提交/远程）
    git:<slug>#latest      最近一次提交
    ci:<项目键>             CI 报告里某个项目的用例结果
    fw:<固件名>             某固件的 version.txt
    file:<slug>/<路径>      项目内被引用的文件（存在性 + 修改时间）
    note:<想法名>           想法讨论记录条数
    decision:<id>           拍板记录（选项与依据）
    source:<id>             数据连接页里注册的来源

三条硬规矩：
1. 解析不到的材料，显式渲染为「未验证」，**不静默丢弃**，也不假装有证据。
2. refs 为空就不渲染这个组件——没有关联就没有「判断依据」可看。
3. internal 项目的提交只显示次数，不显示哈希与提交信息。
"""


def esc(s):
    from html import escape
    return escape("" if s is None else str(s), quote=True)


def _miss(ref, kind, why):
    return {"ref": ref, "kind": kind, "ok": False, "label": ref, "detail": why, "meta": ""}


def _project(ev, slug):
    return (ev.get("projects") or {}).get(slug) or {}


def _is_internal(ev, slug):
    return (_project(ev, slug).get("visibility") == "internal")


def resolve_one(ref, ctx):
    ev = ctx.get("ev") or {}
    ref = (ref or "").strip()
    if not ref:
        return _miss(ref, "空引用", "引用为空")

    head, _, tail = ref.partition(":")
    if not tail:
        return _miss(ref, "格式", "引用格式应为 <类型>:<目标>")

    # ── 提交 / 仓库 ──
    if head == "git":
        slug, _, sel = tail.partition("#")
        slug, _, hsh = slug.partition("@")
        r = _project(ev, slug)
        if not r:
            return _miss(ref, "仓库", "采集结果里没有 %s" % slug)
        if not r.get("is_repo"):
            return _miss(ref, "仓库", "%s 不是可读取的 Git 仓库" % slug)
        internal = _is_internal(ev, slug)
        if sel == "status":
            bits = []
            if r.get("branch"):
                bits.append("分支 %s" % r["branch"])
            if r.get("dirty") is not None:
                bits.append("%d 个未提交改动" % r["dirty"])
            if r.get("ahead"):
                bits.append("领先 %d" % r["ahead"])
            if r.get("behind"):
                bits.append("落后 %d" % r["behind"])
            if internal:
                return {"ref": ref, "ok": True, "kind": "仓库状态",
                        "label": "内部项目（远程/分支/改动不公开）", "detail": "", "meta": slug}
            return {"ref": ref, "ok": True, "kind": "仓库状态",
                    "label": " · ".join(bits) or "无额外状态", "detail": r.get("remote") or "无远程",
                    "meta": slug}
        if sel == "latest" or hsh:
            cs = r.get("commits") or []
            hit = None
            if hsh:
                hit = next((c for c in cs if c["h"] == hsh or c["h"].startswith(hsh)), None)
            elif cs:
                hit = cs[0]
            if not hit:
                return _miss(ref, "提交", "%s 最近 18 条提交里没有 %s" % (slug, hsh or "记录"))
            if internal:
                return {"ref": ref, "ok": True, "kind": "提交",
                        "label": "内部项目提交（信息不公开）", "detail": "", "meta": hit["d"]}
            return {"ref": ref, "ok": True, "kind": "提交",
                    "label": "%s %s" % (hit["h"], hit["s"]), "detail": "", "meta": "%s · %s" % (slug, hit["d"])}
        return _miss(ref, "仓库", "不认识的选择器 %s" % (sel or "（空）"))

    # ── CI ──
    if head == "ci":
        cid = tail
        projs = ((ev.get("ci") or {}).get("projects") or {})
        rec = projs.get(cid)
        gen = (ev.get("ci") or {}).get("generated_at")
        if rec is None:
            if not projs:
                return _miss(ref, "CI", "没有采集到 CI 报告")
            return _miss(ref, "CI", "报告里没有 %s（只有 %s）" % (cid, "、".join(list(projs)[:6])))
        bits = []
        if rec.get("fw_version"):
            bits.append(rec["fw_version"])
        smoke = (rec.get("smoke") or {}).get("verdict")
        if smoke:
            bits.append("smoke %s" % smoke)
        tgt = (rec.get("build") or {}).get("target")
        if tgt:
            bits.append(tgt)
        if rec.get("ok") is False:
            bits.append("整体未通过")
        cases = rec.get("cases") or rec.get("results") or []
        if cases:
            passed = sum(1 for c in cases if str(c.get("status") or c.get("result") or "").lower()
                         in ("pass", "passed", "ok", "success"))
            bits.append("%d/%d 用例通过" % (passed, len(cases)))
        return {"ref": ref, "ok": True, "kind": "CI 报告",
                "label": " · ".join(bits) or "有该项目记录，但没有结论字段",
                "detail": "报告生成 %s" % (str(gen)[:16] if gen else "时间未知"),
                "meta": cid}

    # ── 固件版本 ──
    if head == "fw":
        for f in (ev.get("firmwares") or []):
            if f.get("name") == tail:
                if not f.get("version"):
                    return _miss(ref, "固件", "%s 没有读到 version.txt" % tail)
                return {"ref": ref, "ok": True, "kind": "固件版本",
                        "label": "%s → %s" % (tail, f["version"]), "detail": "", "meta": "version.txt"}
        return _miss(ref, "固件", "采集结果里没有 %s" % tail)

    # ── 项目内文件 ──
    if head == "file":
        for f in (ev.get("files") or []):
            key = "%s/%s" % (f.get("slug"), f.get("path"))
            if key == tail:
                if not f.get("exists"):
                    return _miss(ref, "文件", "%s 不存在" % f.get("path"))
                return {"ref": ref, "ok": True, "kind": "文件",
                        "label": f.get("path"), "detail": "修改于 %s" % (f.get("mtime") or "未知"),
                        "meta": "%s · %sB" % (f.get("slug"), f.get("size"))}
        return _miss(ref, "文件", "没有被采集登记的文件 %s" % tail)

    # ── 想法讨论记录 ──
    if head == "note":
        for it in ((ev.get("ideas") or {}).get("items") or []):
            if it.get("slug") == tail or it.get("file") == tail:
                n = it.get("note_count") or 0
                if not n:
                    return _miss(ref, "讨论记录", "%s 没有讨论记录" % tail)
                last = (it.get("notes") or [])[-1]
                return {"ref": ref, "ok": True, "kind": "讨论记录",
                        "label": "%d 条记录，最近一条：%s" % (n, last.get("text")),
                        "detail": last.get("date") or "", "meta": it.get("title") or tail}
        return _miss(ref, "讨论记录", "想法里没有 %s" % tail)

    # ── 拍板记录 ──
    if head == "decision":
        for d in (ctx.get("decs") or []):
            if d.get("id") == tail:
                return {"ref": ref, "ok": True, "kind": "待拍板",
                        "label": d.get("question"), "detail": d.get("evidence") or "无依据说明",
                        "meta": d.get("impact") or ""}
        return _miss(ref, "待拍板", "decisions.json 里没有 id=%s" % tail)

    # ── 来源 ──
    if head == "source":
        for s in (ev.get("sources") or []):
            if s.get("id") == tail:
                return {"ref": ref, "ok": True, "kind": "来源",
                        "label": s.get("name"), "detail": s.get("scope") or "",
                        "meta": "状态 %s" % s.get("status")}
        return _miss(ref, "来源", "sources.json 里没有 %s" % tail)

    return _miss(ref, "未知类型", "不认识引用类型 %s" % head)


def render(refs, ctx, label="查看判断依据"):
    """refs 为空 → 返回空字符串：没有关联就不宣称有依据。"""
    refs = [r for r in (refs or []) if r]
    if not refs:
        return ""
    items = [resolve_one(r, ctx) for r in refs]
    miss = len([i for i in items if not i["ok"]])
    rows = []
    for i in items:
        cls = "pr" if i["ok"] else "pr miss"
        meta = ('<span class="pr-m">%s</span>' % esc(i["meta"])) if i.get("meta") else ""
        det = ('<span class="pr-d">%s</span>' % esc(i["detail"])) if i.get("detail") else ""
        rows.append('<li class="%s"><span class="pr-k">%s</span>'
                    '<span class="pr-t">%s</span>%s%s</li>' % (
                        cls, esc(i["kind"]), esc(i["label"]), det, meta))
    warn = ('<span class="pr-warn">%d 项未验证</span>' % miss) if miss else ""
    return """<details class="proof"><summary>%s · %d 项%s</summary>
<ul class="proof-list">%s</ul></details>""" % (esc(label), len(items), warn, "".join(rows))


def count_missing(refs, ctx):
    return len([i for i in (resolve_one(r, ctx) for r in (refs or []) if r) if not i["ok"]])
