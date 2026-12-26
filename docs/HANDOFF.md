# 开发交接

## 2026-12-26 OAuth 适配合入

- 改动文件：`loomind_bench/oauth.py`（新增）、`loomind_bench/config.py`、`loomind_bench/web/auth.py`、`loomind_bench/web/server.py`、`tests/test_oauth_flow.py`（新增）、`docs/mcp-oauth-adapter-design.md`、`docs/r7-release.md`、`docs/HANDOFF.md`。
- 行为：`SiteConfig.oauth`（`OAuthConfig`，默认 `enabled=false`）启用时挂载根路径 `/.well-known/oauth-protected-resource`、`/.well-known/oauth-authorization-server`、`/authorize`、`/token`、`/register`、`/revoke`、`/oauth/login`、`/oauth/consent`；`MCPAuthASGIApp` 保留静态 Bearer 与现有工具逻辑，仅追加可选 OAuth verifier；SPA fallback 跳过上述路径。OAuth 状态独立存 `oauth.db`，只保存令牌/授权码哈希。
- SDK 兼容：`_StoredAuthorizationCode` 与 `_StoredRefreshToken` 显式声明 `subject`/`resource`，适配 `mcp>=1.26,<3`（1.26 的基类没有这两个字段）。
- 验证：WSL 仓库内 `PYTHONPATH=.:$HOME/.local/loomind-dev-deps python3 -m pytest -q tests/test_oauth_flow.py` → **1 passed**（隔离临时配置/临时库；覆盖元数据、401 挑战、DCR 拒绝与注册、PKCE 错误/正确、授权码、22 tools、静态 Bearer、refresh 轮换、revoke）。云端 2.1.0rc1 生产节点另行做过公网全链路与现有连接器验证，其结果不写回本仓库的真实凭据。

## 当前状态（2026-12-25）

已完成 **R6.1–R6.5 五阶段对齐**，遵循[页面交付标准](requirements-page-system.md)、[业务与授权边界](requirements-business-system.md)及[开发约束](../skills/loomind-dev-spec/SKILL.md)。所有测试、联调与浏览器验收均在隔离临时目录完成，未写入真实 `instance/`、`instance-real/` 或 `loomind.db`。

### 五阶段关键产出

- **R6.1（任务级协作、身份隔离与计时）**：修复 `r6_store.py` 中 `bump_auth_version()` 在 `r5_members` 存在时的解析崩溃与无心跳计时不伪造工时（`active_display="未启用心跳"`、`claimed_display`）；`loomind_claim / loomind_work` 透传 `heartbeat_enabled`；`loomind_status()` 合并按权限过滤的 R6 活动任务认领条目。
- **R6.2（整图工作流与冲突竞态）**：`r6_workflow.py` 支持 `repo:proj@branch/path` 跨分支非阻塞 `merge_risk` 警告；容量越限（100 节点 / 300 边 / 256 KiB）返回实测值与上限；`propose / patch` 统一返回 `cursor`、`conflicts`、`warnings`、`diff`。
- **R6.3（留言、产物、交接与人工门禁）**：`r6_collab.py` 支持 `r5_doc` 文档引用并校验归属；`returned` 任务重领自动关联 `rework_of_run_id`；`web/r6_api.py` 补齐 `/tasks/{p}/{t}/resume`、`/changes`、`/tasks/{p}/{t}/submit`、`/artifacts` 四个对称 HTTP 路由。
- **R6.4（跨项目发现、受控投影与低 Token 预算）**：`builder.py` 的 `project_compact` 视图附加紧凑 `r6` 摘要；`project_r6_panel()` 对已撤权源项目返回 `unavailable` 脱敏条目；`semantic/documents.py` 新增按授权项目过滤的 `r6_documents()` 只读投影；新增 20 项目 / 100 任务 / 3 并行 Agent 预算与 R4/R5 → R6 隔离迁移演练。
- **R6.5（四页联动与视觉基准对齐）**：新增 `web/src/r6/time.tsx`（统一 `<time dateTime>` + `Intl.DateTimeFormat`）与 `IdeaR6Panel.tsx`（关联线索 + 原生 `<dialog>` 幂等转验证任务）；升级 `CollaborationPage.tsx`（URL 深链、原生 `<dialog>` 发布指令/高风险确认、原生 `<form>` 留言、耗时构成、键盘可达行）、`WorkflowGraph.tsx`（拓扑分层 SVG 有向箭头 + 冲突外绕红虚线、排除自冲突、窄屏自动退化）、`ProjectR6Panel.tsx`（冲突计数与复用确认）、`ScheduleR6Strip.tsx`（切周、图例、双栏交付里程碑）；CSS 启用 `@container`、`content-visibility: auto` 与 `:focus-visible`。

### 三类独立验证证据

| 证据类别 | 结果 | 入口 / 说明 |
|---|---|---|
| 自动化 pytest（R6 全套） | **20 passed** | `tests/test_r6_tasks_r61.py` (7) · `tests/test_r6_workflow_r62.py` (5) · `tests/test_r6_handoff_r63.py` (5) · `tests/test_r6_budgets_and_migration.py` (3) |
| 全量非遗留 pytest 基线 | **242 passed, 2 failed, 7 skipped** | 全部 R6 通过；2 项失败位于非 R6 旧测试：`test_ai_channel_phase_b.py::test_project_progress_requires_revision_and_request_id_and_is_idempotent` 与 `test_r2_discovery.py::test_a05_auth_matrix_ro_wo_revocation_and_workspace_switch` |
| 真实双会话 MCP 联调 | **通过（exit 0，5 步全 ok）** | `examples/r6/verify_dual_mcp.py` → [dual_session_report.json](acceptance/r6/dual_session_report.json)。实测 UTF-8 字节：`discover_index` 1604B/4096B、`resume_pack` 1144B/6144B、`delta_changes` 1064B/2048B、`unchanged` 66B/512B（对照 `legacy_status_plus_timeline` 5262B） |
| 前端主题校验与构建 | **通过（exit 0）** | `cd web && npm run check:theme && npm run build`（3 主题、组件清单、TypeScript、Vite 产物更新至 `loomind_bench/webdist/`） |
| 多视口 Playwright 实屏验收 | **四视口零溢出 + 冲突 `<dialog>` 持久化通过** | `examples/r6/verify_browser.py` → `docs/acceptance/r6/screenshots/`（覆盖 `collaboration-1440/1024/390/320`、`conflict-1024`、`ideas-1024`、`project-1024`、`schedule-1024`、`collaboration-dark-1024`）。已知限制：首屏未登录阶段产生 1 条正常的预登录 401 console 记录；`1440px` 左栏 4 层 DAG 最右节点 `D01` 在内部横向滚动容器内有轻微裁剪 |

## 常用复验命令

```bash
# R6 全套测试（隔离 uv Python 3.14 环境）
uv run --offline --no-project --python 3.14 --with fastapi --with uvicorn --with pydantic --with mcp --with sse-starlette --with python-multipart --with babel --with jsonschema --with pytest --with httpx pytest -v tests/test_r6_tasks_r61.py tests/test_r6_workflow_r62.py tests/test_r6_handoff_r63.py tests/test_r6_budgets_and_migration.py

# 前端校验与构建
cd web && npm run check:theme && npm run build

# 双会话 MCP 联调与预算报告
PYTHONPATH=. uv run --offline --no-project --python 3.14 --with fastapi --with uvicorn --with pydantic --with mcp --with sse-starlette --with python-multipart --with babel --with jsonschema --with httpx python examples/r6/verify_dual_mcp.py

# 多视口浏览器验收（使用本机缓存 Chromium）
PYTHONPATH=. uv run --offline --no-project --python 3.14 --with fastapi --with uvicorn --with pydantic --with mcp --with sse-starlette --with python-multipart --with babel --with jsonschema --with httpx --with playwright python examples/r6/verify_browser.py
```

待用户复核实屏截图并决定工作树提交与线上切换窗口。
