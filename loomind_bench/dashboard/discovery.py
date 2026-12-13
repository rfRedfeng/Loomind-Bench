"""Small read and review surface for semantic discovery."""
from urllib.parse import quote
from uuid import uuid4

from .render import esc, shell

PATH = "/discover.html"
LABELS = {"projects": "项目", "ideas": "想法", "actions": "待办"}
STATUS = {"candidate": "待审阅", "confirmed": "已确认关联", "rejected": "已驳回"}
ERRORS = {
    "semantic_disabled": "语义检索尚未启用。",
    "semantic_not_configured": "请配置 Embedding 服务与可索引的资源。",
    "vector_extension_unavailable": "当前环境未加载 sqlite-vec。",
    "semantic_index_not_ready": "尚未构建向量索引，请先运行 semantic sync。",
    "embedding_destination_not_allowed": "未授权使用配置的 Embedding 端点。",
    "embedding_unreachable": "暂时无法连接 Embedding 服务。",
    "embedding_invalid_response": "Embedding 服务返回的向量不符合当前模型配置。",
    "embedding_credential_missing": "Embedding 服务凭据缺失。",
    "source_not_indexed": "这条来源还没有当前版本的索引。",
    "association_sources_changed": "来源已修改，请先查看新版本并重新提出关联。",
    "revision_conflict": "这条关联已被审阅，请查看当前状态。",
    "validation_failed": "请检查输入后重试。",
}


def _field(name, value):
    return f'<input type="hidden" name="{name}" value="{esc(value)}">'


def _ref(ref, title=None):
    ident = quote(ref["id"], safe="")
    href = {"projects": f"/projects/{ident}.html", "ideas": f"/ideas.html#{ident}",
            "actions": f"/tasks.html#action-{ident}"}[ref["resource"]]
    label = title or f'{LABELS[ref["resource"]]} · {ref["id"]}'
    return f'<a class="link" href="{href}">{esc(label)}</a> <span class="note-m">版本 {ref["revision"]}</span>'


def _results(result, csrf):
    if result is None:
        return ""
    if not result.get("ok"):
        return f'<p class="task-message" role="alert">{esc(ERRORS.get(result["reason"], "语义检索暂不可用。"))}</p>'
    rows = []
    for hit in result["results"]:
        source = hit["source"]
        similar = ""
        if csrf:
            similar = (f'<form method="post" action="{PATH}" aria-label="查找相似资料">'
                       f'{_field("csrf_token", csrf)}{_field("operation", "similar")}'
                       f'{_field("resource", source["resource"])}{_field("record_id", source["id"])}'
                       '<button type="submit" class="task-button">查找相似</button></form>')
        rows.append(f'<li class="row row--block"><strong>{_ref(source, hit["title"])}</strong>'
                    f'<p class="row-sub task-note">{esc(hit["excerpt"])}</p>{similar}</li>')
    coverage = result["coverage"]
    label = f'当前索引覆盖 {coverage["indexed"]} / {coverage["available"]} 条授权记录。'
    if coverage["incomplete"]:
        label += " 这次检索覆盖不完整。"
    return (f'<section aria-labelledby="results"><h2 id="results">检索结果</h2>'
            f'<p class="note-m" role="status">{label}</p><div class="list-card"><ul class="rows">'
            + ("".join(rows) or '<li class="empty">没有可用的索引结果。</li>') + '</ul></div></section>')


def _association(row, index, csrf, failed_id, draft_note):
    ident = row["id"]
    status = row["status"]
    note = f'<p class="task-note">审阅意见：{esc(row["review_note"])}</p>' if row["review_note"] else ""
    review = ""
    if csrf and status in {"candidate", "confirmed"}:
        field = f"review-{index}"
        controls = ('<button class="task-button" name="operation" value="confirm" type="submit">确认关联</button>'
                    if status == "candidate" else "")
        review = f"""<form class="task-form" method="post" action="{PATH}" aria-label="审阅候选关联">
{_field("csrf_token", csrf)}{_field("record_id", ident)}{_field("expected_revision", row["revision"])}
{_field("request_id", uuid4().hex)}
<label for="{field}">审阅意见（必填）</label>
<textarea id="{field}" name="note" required maxlength="1000" rows="2">{esc(draft_note if ident == failed_id else "")}</textarea>
<div class="task-controls">{controls}<button class="task-button" name="operation" value="reject" type="submit">驳回关联</button></div>
</form>"""
    return f"""<li class="row row--block task-row" data-association-id="{esc(ident)}">
<div class="row-head"><strong class="row-main">{_ref(row["source"])} → {_ref(row["target"])}</strong>
<span class="row-meta">{STATUS[status]}</span></div>
<p class="task-note">依据：{esc(row["rationale"])}</p>
<p class="task-note">限制：{esc(row["limitations"])}</p>
<p class="task-note">验证：{esc(row["verification"])}</p>{note}{review}</li>"""


def page(associations, *, csrf="", enabled=False, query="", result=None, feedback="", failed_id="", draft_note=""):
    search = '<p class="note-m">语义检索尚未启用。</p>'
    if enabled and csrf:
        search = f"""<search><form class="task-form" method="post" action="{PATH}" aria-labelledby="search-heading">
{_field("operation", "search")}{_field("csrf_token", csrf)}
<label for="semantic-query">输入问题、技术或能力</label>
<input type="search" id="semantic-query" name="query" maxlength="2000" value="{esc(query)}" required>
<button class="task-button" type="submit">搜索资料</button>
</form></search>"""
    reviews = "".join(_association(row, index, csrf, failed_id, draft_note)
                      for index, row in enumerate(associations.get("records", [])))
    alert = (f'<p class="task-message" role="{"alert" if failed_id else "status"}">{esc(feedback)}</p>'
             if feedback else "")
    more = '<p class="note-m">只展示最近 50 条当前关联。</p>' if associations.get("has_more") else ""
    body = f"""<section class="page-head"><h1>发现与联想</h1>
<p class="lede">搜索工作资料，审阅有来源和验证步骤的关联。</p></section>
{alert}
<section class="panel"><h2 id="search-heading">语义发现</h2>{search}</section>
{_results(result, csrf)}
<section><h2>关联提案</h2>{more}
<div class="list-card"><ul class="rows">{reviews or '<li class="empty">暂无当前关联。</li>'}</ul></div>
</section>"""
    return shell("discovery", "工作空间 / 发现与联想", body, page_class="page--read")
