import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import Layout from "../components/Layout";
import Chip from "../components/Chip";
import { Async, Empty } from "../components/States";
import { useProject } from "../hooks/useData";
import PageHost from "../page-system/PageHost";
import { request } from "../api";
import type { Decision, Project, ProjectBlock, ProjectBlockItem, ProjectIssue, ProjectResource, TimelineItem } from "../api";
import { mdToHtml } from "../lib/markdown";
import "./project-detail.css";

type DetailPayload = {
  project?: Project;
  parent?: { slug: string; name: string } | null;
  children?: Project[];
  active_claim?: { slug: string; by?: string; note?: string; expires_in_min?: number } | null;
  can_write?: boolean;
  timeline?: TimelineItem[];
  actions?: { text?: string; title?: string; status?: string; why?: string; created_at?: string }[];
  decisions?: (Decision & { evidence?: string; impact?: string })[];
};

type WorkspaceTab = "overview" | "modules" | "issues" | "resources" | "history";

const DETAIL_TYPE_LABEL: Record<string, string> = {
  delivery: "工程交付",
  personal: "个人计划",
  research: "调研探索",
  maintenance: "持续维护",
};

function statusTone(status?: string): "default" | "accent" | "ok" | "warn" | "bad" {
  if (!status) return "default";
  if (/已交付|已测试|已验证|已完成|完成|已解决|ok/i.test(status)) return "ok";
  if (/待核实|部分实现|已有代码|进行|收尾|限期|阻塞|warn/i.test(status)) return "warn";
  if (/未实现|未开始|失败|高风险|bad/i.test(status)) return "bad";
  return "default";
}

function renderBlockContent(name: string, blk: ProjectBlock) {
  const items = Array.isArray(blk.items) ? blk.items : [];
  if (items.length > 0) {
    const groups: string[] = [];
    for (const it of items) {
      const g = it.group || "";
      if (!groups.includes(g)) groups.push(g);
    }
    const showGroupHeader = groups.length > 1 || (groups.length === 1 && groups[0] !== "");
    return (
      <div>
        {groups.map((g) => (
          <div key={g || "__default"}>
            {showGroupHeader && g && <div className="proj-group-title">{g}</div>}
            <ul className="proj-item-list">
              {items
                .filter((it) => (it.group || "") === g)
                .map((it: ProjectBlockItem, idx: number) => (
                  <li key={`${it.name}-${idx}`} className="proj-item-row">
                    <div className="proj-item-head">
                      <span className="proj-item-name">{it.name}</span>
                      {it.status && <Chip tone={statusTone(it.status)}>{it.status}</Chip>}
                    </div>
                    {it.note && <p className="proj-item-note">{it.note}</p>}
                    {it.evidence && <p className="proj-evidence">依据：{it.evidence}</p>}
                  </li>
                ))}
            </ul>
          </div>
        ))}
      </div>
    );
  }
  if (blk.body) {
    return (
      <div className="proj-card-body">
        <div className="prose-loomind text-sm" dangerouslySetInnerHTML={{ __html: mdToHtml(blk.body) }} />
      </div>
    );
  }
  return (
    <div className="proj-card-body">
      <p className="text-xs text-faint">模块「{name}」暂无条目。</p>
    </div>
  );
}

function ProjectDetail({ slug }: { slug: string }) {
  const detail = useProject(slug);
  const [tab, setTab] = useState<WorkspaceTab>("overview");
  const [composer, setComposer] = useState<"progress" | "claim" | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [text, setText] = useState("");
  const [nextStep, setNextStep] = useState("");
  const [claimNote, setClaimNote] = useState("");
  const [releaseOnSave, setReleaseOnSave] = useState(true);

  useEffect(() => {
    setTab("overview");
    setComposer(null);
    setMsg("");
    setErr("");
    setText("");
    setNextStep("");
    setClaimNote("");
  }, [slug]);

  const callApi = async (path: string, body: Record<string, unknown>, label: string) => {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const res = await request<{ ok?: boolean; message?: string; detail?: string }>(path, {
        method: "POST",
        body: JSON.stringify(body),
      });
      if (res && res.ok === false) throw new Error(res.message || res.detail || "操作失败");
      setMsg(label + "成功。");
      setComposer(null);
      detail.reload();
      return true;
    } catch (e) {
      setErr((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  return (
    <Async state={detail}>
      {(raw: Record<string, unknown>) => {
        const d = raw as DetailPayload;
        const p = (d.project || {}) as Project;
        const parent = d.parent || null;
        const children = d.children || [];
        const activeClaim = d.active_claim || null;
        const canWrite = Boolean(d.can_write);
        const blocks = Object.entries(p.blocks || {});
        const issues = (p.issues || []) as ProjectIssue[];
        const decisions = d.decisions || [];
        const actions = d.actions || [];
        const resources = (p.resources || []) as ProjectResource[];
        const milestones = p.progress || [];
        const timeline = d.timeline || [];
        const canClaim = !p.parent && p.status_code !== "paused" && Boolean(p.status_code);

        const issueCount = issues.length + decisions.length;
        const resourceCount = resources.length + (p.path ? 1 : 0);
        const historyCount = milestones.length + timeline.length;

        const modulesSection = blocks.length > 0 && (
          <section aria-label="项目模块">
            <div className="proj-blocks-grid">
              {blocks.map(([name, blk]) => (
                <article key={name} className="proj-card">
                  <div className="proj-card-head">
                    <h3>{name}</h3>
                    {Array.isArray(blk.items) && blk.items.length > 0 && (
                      <Chip>{blk.items.length} 项</Chip>
                    )}
                  </div>
                  {renderBlockContent(name, blk)}
                </article>
              ))}
            </div>
          </section>
        );

        const issuesSection = (
          <section aria-label="问题与决策" className="proj-two-col">
            <article className="proj-card">
              <div className="proj-card-head">
                <h3>已知问题</h3>
                <Chip>{issues.length}</Chip>
              </div>
              {issues.length > 0 ? (
                <ul className="proj-item-list">
                  {issues.map((issue, i) => (
                    <li key={`${issue.title}-${i}`} className="proj-item-row">
                      <div className="proj-item-head">
                        <span className="proj-item-name">{issue.title}</span>
                        {issue.status && <Chip tone={statusTone(issue.status)}>{issue.status}</Chip>}
                      </div>
                      {issue.detail && <p className="proj-item-note">{issue.detail}</p>}
                      {issue.evidence && <p className="proj-evidence">依据：{issue.evidence}</p>}
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="proj-card-body">
                  <Empty>暂无记录问题。</Empty>
                </div>
              )}
            </article>

            <article className="proj-card">
              <div className="proj-card-head">
                <h3>待拍板决策</h3>
                <Chip>{decisions.length}</Chip>
              </div>
              {decisions.length > 0 ? (
                <ul className="proj-item-list">
                  {decisions.map((dec, i) => (
                    <li key={dec.slug || i} className="proj-item-row">
                      <div className="proj-item-head">
                        <span className="proj-item-name">{dec.question}</span>
                        {dec.blocking && <Chip tone="warn">阻塞中</Chip>}
                      </div>
                      {dec.evidence && <p className="proj-item-note">{dec.evidence}</p>}
                      {Array.isArray(dec.options) && dec.options.length > 0 && (
                        <div className="mt-1 flex flex-wrap gap-1.5">
                          {dec.options.map((opt, oi) => (
                            <Chip key={oi}>{opt}</Chip>
                          ))}
                        </div>
                      )}
                      {dec.impact && <p className="proj-evidence">影响：{dec.impact}</p>}
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="proj-card-body">
                  <Empty>暂无待拍板事项。</Empty>
                </div>
              )}
            </article>
          </section>
        );

        const resourcesSection = (
          <section aria-label="资料与入口" className="proj-card">
            <div className="proj-card-head">
              <h3>资料与工作入口</h3>
              <Chip>{resourceCount}</Chip>
            </div>
            <ul className="proj-item-list">
              {p.path && (
                <li className="proj-item-row">
                  <div className="proj-item-head">
                    <span className="proj-item-name">工作目录</span>
                    <Chip tone="accent">repo</Chip>
                  </div>
                  <p className="proj-evidence">{p.path}</p>
                </li>
              )}
              {resources.map((res, i) => (
                <li key={`${res.name}-${i}`} className="proj-item-row">
                  <div className="proj-item-head">
                    <span className="proj-item-name">{res.name}</span>
                    {res.kind && <Chip>{res.kind}</Chip>}
                  </div>
                  {res.path && <p className="proj-evidence">{res.path}</p>}
                </li>
              ))}
              {!p.path && resources.length === 0 && (
                <li className="proj-item-row">
                  <Empty>暂无资料与路径配置。</Empty>
                </li>
              )}
            </ul>
          </section>
        );

        const historySection = (
          <section aria-label="进展时间线" className="proj-two-col">
            <article className="proj-card">
              <div className="proj-card-head">
                <h3>关键进展记录</h3>
                <Chip>{milestones.length}</Chip>
              </div>
              {milestones.length > 0 ? (
                <div>
                  {[...milestones].reverse().map((m, i) => (
                    <div key={i} className="proj-timeline-row">
                      <span className="proj-timeline-date">{m.date}</span>
                      <span className="text-ink">{m.text}</span>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="proj-card-body">
                  <Empty>暂无里程碑记录。</Empty>
                </div>
              )}
            </article>

            <article className="proj-card">
              <div className="proj-card-head">
                <h3>近 30 天动态</h3>
                <Chip>{timeline.length}</Chip>
              </div>
              {timeline.length > 0 ? (
                <div>
                  {timeline.slice(0, 16).map((ev, i) => (
                    <div key={i} className="proj-timeline-row">
                      <span className="proj-timeline-date">
                        {ev.date}
                        {ev.at ? ` ${ev.at}` : ""}
                      </span>
                      <div className="min-w-0 flex-1">
                        {ev.actor && <Chip>{ev.actor}</Chip>}{" "}
                        <span className="text-dim">{ev.summary}</span>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="proj-card-body">
                  <Empty>最近 30 天暂无动态。</Empty>
                </div>
              )}
            </article>
          </section>
        );

        return (
          <div className="proj-workspace">
            <div className="proj-breadcrumb">
              {parent ? (
                <Link to={`/projects/${encodeURIComponent(parent.slug)}`} className="btn text-xs">
                  ← 返回父项目：{parent.name}
                </Link>
              ) : (
                <Link to="/projects" className="btn text-xs">
                  ← 返回项目列表
                </Link>
              )}
              {p.updated_at && (
                <span className="text-xs text-faint">最近更新：{p.updated_at.slice(0, 16).replace("T", " ")}</span>
              )}
            </div>

            <header className="proj-hero">
              <div className="proj-hero-top">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h1 className="proj-hero-title">{p.name || slug}</h1>
                    <Chip tone={statusTone(p.status)}>{p.status}</Chip>
                    {Boolean(p.is_main) && <Chip tone="accent">主攻项目</Chip>}
                    {activeClaim && (
                      <Chip tone="accent">
                        {activeClaim.by || "当前"} 跟进中 · 剩 {activeClaim.expires_in_min ?? "—"} 分钟
                      </Chip>
                    )}
                  </div>
                  <div className="proj-hero-meta mt-2">
                    {(p.domain || p.kind) && <Chip>{p.domain || p.kind}</Chip>}
                    {p.detail_type && <Chip>{DETAIL_TYPE_LABEL[p.detail_type] || p.detail_type}</Chip>}
                    {p.deadline && <Chip tone={typeof p.days_left === "number" && p.days_left <= 7 ? "bad" : "default"}>截止 {p.deadline}</Chip>}
                    {typeof p.days_left === "number" && <Chip tone={p.days_left <= 7 ? "bad" : "default"}>剩余 {p.days_left} 天</Chip>}
                    {children.length > 0 && <Chip>{children.length} 个子项目</Chip>}
                    {p.visibility === "internal" && <Chip>内部项目</Chip>}
                  </div>
                </div>

                {canWrite && (
                  <div className="proj-hero-actions">
                    <button
                      type="button"
                      className="btn-primary text-xs"
                      aria-expanded={composer === "progress"}
                      disabled={busy}
                      onClick={() => {
                        setComposer((cur) => (cur === "progress" ? null : "progress"));
                        setErr("");
                        setMsg("");
                      }}
                    >
                      ＋ 记录进展
                    </button>
                    {canClaim &&
                      (activeClaim ? (
                        <button
                          type="button"
                          className="btn text-xs"
                          disabled={busy}
                          onClick={() =>
                            void callApi("/api/v1/release", { slug, by: activeClaim.by || "web", force: true }, "结束跟进")
                          }
                        >
                          结束跟进
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="btn text-xs"
                          aria-expanded={composer === "claim"}
                          disabled={busy}
                          onClick={() => {
                            setComposer((cur) => (cur === "claim" ? null : "claim"));
                            setErr("");
                            setMsg("");
                          }}
                        >
                          开始跟进
                        </button>
                      ))}
                  </div>
                )}
              </div>

              {(p.goal || p.what) && <p className="proj-goal">{p.goal || p.what}</p>}

              {msg && (
                <p role="status" className="text-xs text-ok">
                  {msg}
                </p>
              )}
              {err && (
                <p role="alert" className="text-xs text-bad">
                  {err}
                </p>
              )}
            </header>

            {canWrite && composer === "progress" && (
              <form
                className="proj-composer"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!text.trim()) return;
                  void callApi(
                    "/api/v1/progress",
                    {
                      slug,
                      text: text.trim(),
                      next: nextStep.trim() || undefined,
                      by: activeClaim?.by || "web",
                      release: activeClaim ? releaseOnSave : false,
                    },
                    "记录进展",
                  ).then((ok) => {
                    if (ok) {
                      setText("");
                      setNextStep("");
                    }
                  });
                }}
              >
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-sm font-semibold">记录本次进展</h2>
                  <button type="button" className="btn px-2 py-1 text-xs" onClick={() => setComposer(null)}>
                    收起
                  </button>
                </div>
                <textarea
                  className="input"
                  rows={2}
                  aria-label="本次进展内容"
                  placeholder="简要说明完成了什么、关键产出或结论（更新将写入时间线并刷新当前状态）"
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  disabled={busy}
                  required
                />
                <input
                  className="input"
                  aria-label="下一步计划"
                  placeholder="下一步计划（可选，填写后会同步更新卡片中的「下一步」）"
                  value={nextStep}
                  onChange={(e) => setNextStep(e.target.value)}
                  disabled={busy}
                />
                <div className="flex flex-wrap items-center justify-between gap-3">
                  {activeClaim ? (
                    <label className="flex items-center gap-2 text-xs text-dim">
                      <input
                        type="checkbox"
                        checked={releaseOnSave}
                        onChange={(e) => setReleaseOnSave(e.target.checked)}
                      />
                      保存后结束当前跟进锁定
                    </label>
                  ) : (
                    <span className="text-xs text-faint">提交后将写入项目动态并刷新页面状态</span>
                  )}
                  <button type="submit" className="btn-primary text-xs" disabled={busy || !text.trim()}>
                    {busy ? "保存中…" : "保存进展"}
                  </button>
                </div>
              </form>
            )}

            {canWrite && composer === "claim" && (
              <form
                className="proj-composer"
                onSubmit={(e) => {
                  e.preventDefault();
                  void callApi(
                    "/api/v1/claim",
                    { slug, by: "web", note: claimNote.trim() },
                    "开始跟进",
                  ).then((ok) => {
                    if (ok) setClaimNote("");
                  });
                }}
              >
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-sm font-semibold">标记由我跟进（防多端并行冲突）</h2>
                  <button type="button" className="btn px-2 py-1 text-xs" onClick={() => setComposer(null)}>
                    取消
                  </button>
                </div>
                <div className="flex flex-wrap gap-2">
                  <input
                    className="input flex-1"
                    aria-label="跟进备注"
                    placeholder="要处理什么（可选，例如：录 30 秒演示 / 补测试用例）"
                    value={claimNote}
                    onChange={(e) => setClaimNote(e.target.value)}
                    disabled={busy}
                  />
                  <button type="submit" className="btn-primary text-xs" disabled={busy}>
                    {busy ? "提交中…" : "确认开始跟进"}
                  </button>
                </div>
              </form>
            )}

            <nav className="proj-tabs" role="tablist" aria-label="项目工作区视图">
              <button
                type="button"
                role="tab"
                aria-selected={tab === "overview"}
                className={`proj-tab ${tab === "overview" ? "is-active" : ""}`}
                onClick={() => setTab("overview")}
              >
                全部概览
              </button>
              {blocks.length > 0 && (
                <button
                  type="button"
                  role="tab"
                  aria-selected={tab === "modules"}
                  className={`proj-tab ${tab === "modules" ? "is-active" : ""}`}
                  onClick={() => setTab("modules")}
                >
                  项目模块
                  <span className="proj-tab-count">{blocks.length}</span>
                </button>
              )}
              <button
                type="button"
                role="tab"
                aria-selected={tab === "issues"}
                className={`proj-tab ${tab === "issues" ? "is-active" : ""}`}
                onClick={() => setTab("issues")}
              >
                问题与决策
                <span className="proj-tab-count">{issueCount}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === "resources"}
                className={`proj-tab ${tab === "resources" ? "is-active" : ""}`}
                onClick={() => setTab("resources")}
              >
                资料与入口
                <span className="proj-tab-count">{resourceCount}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === "history"}
                className={`proj-tab ${tab === "history" ? "is-active" : ""}`}
                onClick={() => setTab("history")}
              >
                进展时间线
                <span className="proj-tab-count">{historyCount}</span>
              </button>
            </nav>

            {tab === "overview" && (
              <>
                <section aria-label="概况与当前焦点" className="proj-hero-grid">
                  <article className="proj-card">
                    <div className="proj-card-head">
                      <h3>项目概况</h3>
                    </div>
                    <div className="proj-card-body">
                      {(p.brief || p.what) && (
                        <div
                          className="prose-loomind text-sm"
                          dangerouslySetInnerHTML={{ __html: mdToHtml(p.brief || p.what || "") }}
                        />
                      )}
                      <div className="proj-kv-list">
                        {p.doing && (
                          <div className="proj-kv">
                            <span className="proj-kv-label">当前状态</span>
                            <span className="min-w-0 flex-1 text-ink">{p.doing}</span>
                          </div>
                        )}
                        {p.note && (
                          <div className="proj-kv">
                            <span className="proj-kv-label">补充说明</span>
                            <span className="min-w-0 flex-1 text-dim">{p.note}</span>
                          </div>
                        )}
                      </div>
                      {Array.isArray(p.brief_refs) && p.brief_refs.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                          {p.brief_refs.map((ref, idx) => (
                            <Chip key={idx}>{ref}</Chip>
                          ))}
                        </div>
                      )}
                    </div>
                  </article>

                  <article className="proj-card">
                    <div className="proj-card-head">
                      <h3>当前焦点</h3>
                    </div>
                    <div className="proj-card-body">
                      {p.focus?.title || p.focus?.detail ? (
                        <div className="proj-focus-callout">
                          {p.focus.title && <strong>{p.focus.title}</strong>}
                          {p.focus.detail && <p>{p.focus.detail}</p>}
                        </div>
                      ) : (
                        <p className="text-sm text-dim">{p.next || "暂无指定焦点。"}</p>
                      )}
                      {p.deadline && (
                        <div className="proj-countdown">
                          <div>
                            <div className="text-xs text-faint">距离目标截止</div>
                            <div className="text-xs text-dim">{p.deadline}</div>
                          </div>
                          <strong>{typeof p.days_left === "number" ? `${p.days_left} 天` : "—"}</strong>
                        </div>
                      )}
                    </div>
                  </article>
                </section>

                {children.length > 0 && (
                  <section aria-label="子项目">
                    <div className="mb-2 flex items-center gap-2">
                      <h2 className="text-sm font-semibold text-ink">子项目</h2>
                      <Chip>{children.length}</Chip>
                    </div>
                    <div className="proj-sub-grid">
                      {children.map((ch) => (
                        <Link key={ch.slug} to={`/projects/${encodeURIComponent(ch.slug)}`} className="proj-sub-card">
                          <div className="proj-item-head">
                            <span className="proj-item-name">{ch.name}</span>
                            <Chip tone={statusTone(ch.status)}>{ch.status}</Chip>
                          </div>
                          {(ch.what || ch.doing) && (
                            <p className="proj-item-note">{ch.what || ch.doing}</p>
                          )}
                          <div className="mt-auto flex items-center justify-between pt-2 text-xs">
                            <span className="text-faint">{ch.domain || ch.kind || ""}</span>
                            <span className="font-semibold text-accent">进入详情 →</span>
                          </div>
                        </Link>
                      ))}
                    </div>
                  </section>
                )}

                {modulesSection}

                <section aria-label="下一步与行动项" className="proj-two-col">
                  <article className="proj-card">
                    <div className="proj-card-head">
                      <h3>下一步与行动清单</h3>
                      <Chip>{actions.length + (p.next ? 1 : 0)}</Chip>
                    </div>
                    {p.next || actions.length > 0 ? (
                      <ul className="proj-item-list">
                        {p.next && (
                          <li className="proj-item-row">
                            <div className="proj-item-head">
                              <span className="proj-item-name">主线下一步</span>
                              <Chip tone="accent">优先</Chip>
                            </div>
                            <p className="proj-item-note">{p.next}</p>
                          </li>
                        )}
                        {actions.map((a, i) => (
                          <li key={i} className="proj-item-row">
                            <div className="proj-item-head">
                              <span className="proj-item-name">{a.title || a.text}</span>
                              {a.status && <Chip tone={statusTone(a.status)}>{a.status}</Chip>}
                            </div>
                            {a.why && <p className="proj-item-note">{a.why}</p>}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <div className="proj-card-body">
                        <Empty>暂无行动项。</Empty>
                      </div>
                    )}
                  </article>

                  <article className="proj-card">
                    <div className="proj-card-head">
                      <h3>问题与待拍板摘要</h3>
                      <Chip>{issueCount}</Chip>
                    </div>
                    {issueCount > 0 ? (
                      <ul className="proj-item-list">
                        {issues.slice(0, 4).map((issue, i) => (
                          <li key={`iss-${i}`} className="proj-item-row">
                            <div className="proj-item-head">
                              <span className="proj-item-name">{issue.title}</span>
                              {issue.status && <Chip tone={statusTone(issue.status)}>{issue.status}</Chip>}
                            </div>
                            {issue.detail && <p className="proj-item-note">{issue.detail}</p>}
                          </li>
                        ))}
                        {decisions.slice(0, 4).map((dec, i) => (
                          <li key={`dec-${dec.slug || i}`} className="proj-item-row">
                            <div className="proj-item-head">
                              <span className="proj-item-name">{dec.question}</span>
                              <Chip tone={dec.blocking ? "warn" : "default"}>
                                {dec.blocking ? "阻塞决策" : "待拍板"}
                              </Chip>
                            </div>
                            {dec.evidence && <p className="proj-item-note">{dec.evidence}</p>}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <div className="proj-card-body">
                        <Empty>当前无已知问题或阻塞决策。</Empty>
                      </div>
                    )}
                  </article>
                </section>

                <div className="proj-two-col">
                  {resourcesSection}
                  <article className="proj-card">
                    <div className="proj-card-head">
                      <h3>近期动态与里程碑</h3>
                      <Chip>{historyCount}</Chip>
                    </div>
                    {historyCount > 0 ? (
                      <div>
                        {[...milestones]
                          .reverse()
                          .slice(0, 6)
                          .map((m, i) => (
                            <div key={`ms-${i}`} className="proj-timeline-row">
                              <span className="proj-timeline-date">{m.date}</span>
                              <span className="min-w-0 flex-1 text-ink">{m.text}</span>
                            </div>
                          ))}
                        {timeline.slice(0, 6).map((ev, i) => (
                          <div key={`tl-${i}`} className="proj-timeline-row">
                            <span className="proj-timeline-date">
                              {ev.date}
                              {ev.at ? ` ${ev.at}` : ""}
                            </span>
                            <span className="min-w-0 flex-1 text-dim">
                              {ev.actor ? `[${ev.actor}] ` : ""}
                              {ev.summary}
                            </span>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <div className="proj-card-body">
                        <Empty>暂无进展记录。</Empty>
                      </div>
                    )}
                  </article>
                </div>
              </>
            )}

            {tab === "modules" && (modulesSection || <Empty>暂无自定义模块。</Empty>)}
            {tab === "issues" && issuesSection}
            {tab === "resources" && resourcesSection}
            {tab === "history" && historySection}
          </div>
        );
      }}
    </Async>
  );
}

export default function Projects() {
  const { slug } = useParams();
  if (slug) return <Layout title="项目详情"><ProjectDetail slug={slug} /></Layout>;
  return <PageHost id="projects" />;
}
