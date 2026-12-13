"""Human-facing forms and summary for the shared actions resource."""
from __future__ import annotations

from uuid import uuid4

from .render import esc, shell


STATUS_LABELS = {"open": "待完成", "completed": "已完成"}
PATH = "/tasks.html"


def active_tasks(rows):
    return [row for row in rows if row["status"] in STATUS_LABELS]


def counts(rows):
    return sum(row["status"] == "open" for row in rows), sum(row["status"] == "completed" for row in rows)


def summary(rows):
    pending, done = counts(rows)
    recent = "".join(
        f'<li class="row"><span class="row-main">{esc(row["title"])}</span>'
        f'<span class="row-meta">{STATUS_LABELS[row["status"]]}</span></li>'
        for row in rows[:5]
    ) or '<li class="empty">暂无待办</li>'
    return f"""<section class="ov-sec" id="ov-tasks">
  <div class="sechead"><h2>待办</h2><a class="link" href="{PATH}">打开待办</a></div>
  <p class="note-m" data-task-counts>待完成 {pending} 项 · 已完成 {done} 项</p>
  <div class="list-card"><ul class="rows" data-task-recent>{recent}</ul></div>
</section>"""


OVERVIEW_REFRESH = """
<script>
(() => {
  const summary = document.getElementById('ov-tasks');
  const changes = new EventSource('/api/v1/stream');
  let busy = false;
  let pending = false;
  async function refresh() {
    pending = true;
    if (busy) return;
    busy = true;
    try {
      while (pending) {
        pending = false;
        const response = await fetch('/api/v1/dashboard/tasks-summary', {cache: 'no-store'});
        if (!response.ok) {
          if (response.status === 401 || response.status === 403) changes.close();
          return;
        }
        const fresh = new DOMParser().parseFromString(await response.text(), 'text/html');
        for (const selector of ['[data-task-counts]', '[data-task-recent]']) {
          const updated = fresh.querySelector(selector);
          if (updated) summary.querySelector(selector).replaceWith(updated);
        }
      }
    } catch {
      // Keep the current content if disconnected. The next connection refreshes it.
    } finally {
      busy = false;
    }
  }
  changes.addEventListener('connected', refresh);
  changes.addEventListener('update', event => {
    if (JSON.parse(event.data).type === 'actions') refresh();
  });
})();
</script>
"""


def _fields(operation, csrf, row=None):
    values = {"operation": operation, "csrf_token": csrf, "request_id": uuid4().hex}
    if row is not None:
        values.update(id=row["id"], expected_revision=row["revision"])
    return "".join(f'<input type="hidden" name="{key}" value="{esc(value)}">' for key, value in values.items())


def _form_fields(key, title="", why=""):
    return f"""
<label for="{key}-title">标题（必填）</label>
<input id="{key}-title" name="title" required maxlength="500" value="{esc(title)}">
<label for="{key}-why">备注</label>
<textarea id="{key}-why" name="why" rows="3" maxlength="10000">{esc(why)}</textarea>
"""


def _row(row, index, csrf, draft):
    task_id = esc(row["id"])
    title = esc(row["title"])
    note = f'<p class="row-sub task-note">{esc(row["why"])}</p>' if row.get("why") else ""
    label = STATUS_LABELS[row["status"]]
    controls = ""
    if csrf:
        key = f"task-{index}"
        editing = draft if draft and draft["id"] == row["id"] and draft["operation"] == "update" else None
        fields = _form_fields(key, editing["title"] if editing else row["title"],
                              editing["why"] if editing else row.get("why", ""))
        state_op, state_label = ("complete", "标记完成") if row["status"] == "open" else ("reopen", "重新打开")
        save_label = "按我的输入保存" if editing else "保存修改"
        current = (f'<p class="note-m">当前已保存的标题：{title}</p>{note}'
                   if editing and editing["revision"] != row["revision"] else "")
        controls = f"""<div class="task-controls">
<form method="post" action="{PATH}" aria-label="{state_label}：{title}">
  {_fields(state_op, csrf, row)}
  <button class="task-button" type="submit">{state_label}</button>
</form>
<details class="task-edit"{' open' if editing else ''}>
  <summary>修改</summary>
  <form class="task-form" method="post" action="{PATH}" aria-label="修改：{title}">
    {_fields("update", csrf, row)}
    {current}{fields}
    <button class="task-button" type="submit">{save_label}</button>
  </form>
</details></div>"""
    return f"""<li class="row row--block task-row" id="action-{task_id}" data-task-id="{task_id}">
<div class="row-head"><strong class="row-main">{title}</strong><span class="row-meta">{label}</span></div>
{note}{controls}</li>"""


def page(rows, csrf="", *, message="", error=False, draft=None):
    pending, done = counts(rows)
    status = (f'<p class="task-message" role="{"alert" if error else "status"}">{esc(message)}</p>'
              if message else "")
    editor = ""
    if csrf:
        initial = draft if draft and draft["operation"] == "create" else {}
        fields = _form_fields("new-task", initial.get("title", ""), initial.get("why", ""))
        editor = f"""<section class="panel">
<h2 id="new-task-heading">新增待办</h2>
<form class="task-form" action="{PATH}" method="post" aria-labelledby="new-task-heading">
  {_fields("create", csrf)}
  {fields}
  <button class="task-button" type="submit">添加待办</button>
</form></section>"""
    if draft and draft["operation"] == "update" and not any(row["id"] == draft["id"] for row in rows):
        editor += (f'<section class="panel"><h2>未保存的输入</h2>'
                   f'<p>{esc(draft["title"])}</p><p class="task-note">{esc(draft["why"])}</p></section>')
    rows_html = "".join(_row(row, index, csrf, draft) for index, row in enumerate(rows))
    body = f"""<section class="page-head"><h1>待办</h1><p class="lede">待完成 {pending} 项 · 已完成 {done} 项</p></section>
{status}{editor}
<section><h2>待办列表</h2>
<div class="list-card"><ul class="rows">{rows_html or '<li class="empty">暂无待办</li>'}</ul></div>
</section>"""
    return shell("tasks", "工作空间 / 待办", body, page_class="page--read")
