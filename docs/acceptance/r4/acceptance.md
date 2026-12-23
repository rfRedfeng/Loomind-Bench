# R4.1 验收记录

日期为 2026-12-23。
基线：本地 `0a84dff` 上的未提交工作树（含该提交后已有的文档改动与本次 R4.1 改动，未发布、未部署）。

## 结论

R4.1-A/B/C 的独立能力与组合闭环已实现并通过自动化测试；公开 Skills、合成示例、双会话公开 HTTP 回放和真实浏览器（1280/390）闭环已跑通。**V7 要求两个互不共享历史的真实外部会话（由宿主里的模型仅凭用户原话与公开 Skills 执行），本次环境没有可用外部模型宿主会话，因此 V7 只完成确定性公开入口回放与人工浏览器交互，不能由脚本回放替代真实外部会话。首版 V1–V7 尚未全部签收，暂不进入 R4.2。**

| 单元 | 状态 | 实现与验证入口 |
|---|---|---|
| A1 规则维护 | 通过 | `loomind_bench/core/project_organization.py`（新）、`business_ops/projects.py`；`tests/test_r4_project_organization.py` |
| A2 项目发现 | 通过 | `builder.py`、`agent/mcp.py`、`web/builder_api.py`、`sdk.py`；`tests/test_r4_project_organization.py` |
| B1 业务同步 | 通过 | `operations.py`、`datasets.py`、`builder.py`、`schemas.py`；`tests/test_r4_collaboration.py` |
| B2 卡片表达 | 通过 | `builder.py`、`RecordTable.tsx`、`records.css`、两份组件清单；`tests/test_r4_collaboration.py`、浏览器验收 |
| C1 标注操作 | 通过 | `business_ops/annotations.py`（新）、`db.py`、`resources.py`、`business_ops/__init__.py`、`common.py`；`tests/test_r4_annotations.py` |
| C2 批量读取与权限边界 | 通过 | `web/data_api.py`、`hooks/useAnnotations.ts`、`hooks/useSessionActor.ts`、`page-system/annotations.ts`；`tests/test_r4_annotations.py`、浏览器验收 |
| C3 标注交互 | 通过 | `web/src/components/AnnotationControls.tsx`；`tests/test_r4_annotations.py`、浏览器验收 |
| D 会话接续与公开入口 | 部分（真实外部 V7 待验） | 两份 Skills、`examples/r4/`、`dual_session.py`、`verify_browser.py`、`docs/acceptance/r4/dual-session_report.json` |

## V1–V7 证据

| 编号 | 结论 | 证据 |
|---|---|---|
| V1 项目与规则 | 通过 | A1/A2 用例 4 项通过：缺失规则返回 `organization_missing`，未知项目 404、无权 403；expected_revision 陈旧写入 409 且保留原值；普通 `update` 不能直写 `extra.organization`；项目进展不使规则缓存失效；维护后 revision 1→2。双会话回放步骤 3–4、12、17–18 覆盖新会话发现、已知版本精简和规则更新。 |
| V2 确认与恢复 | 通过 | `test_r4_collaboration.py` 覆盖确认前仅预览、发布重试同 request_id 不重复建应用；`test_v2_publish_then_failed_rule_write_recovers_without_duplicates` 模拟发布后规则写入失败（陈旧版本 409），重读后重试成功，只有 1 个应用目录、1 条区域和 1 个目标。 |
| V3 增量同步 | 通过 | B1 与组合用例覆盖零/一/多匹配、`ambiguous` 不写、仅改变更字段、同 request_id 重放、异参 409 `idempotency_conflict`、陈旧更新 409 `revision_conflict`、事件只在真实变更时发布。双会话回放将 `rec-0002` 更新到 revision 2（`summary`、`next_step`），重放保持同一 ID/版本，记录总数保持 4。 |
| V4 人工反馈 | 通过 | C1 用例覆盖标记、备注、同时更新、取消标记保留备注、冲突、幂等重试、删除重建失效、来源替换（`replaced`）、来源更新版本差、重启后持久化。双会话回放 3 条反馈均可找回：候选已标记+备注、已实现仅备注、风险取消标记后保留备注；来源更新后备注仍在；第二会话完整发现最新规则（revision 2）并定位 `rec-0002` 更新到 revision 3，标注仍保留。 |
| V5 访问边界 | 通过 | C1/A2 用例验证无权、撤权、跨项目绑定、未授权来源、普通 Agent 只读/不可写。双会话回放：只读助手可读反馈但写返回 403 `Write token required`；仅数据权限 Agent 读写标注均 403；跨项目发现 403；未授权数据集 403 且未返回受限 canary；跨项目绑定 409 `ownership_mismatch` 且规则不变；被拒尝试后源标注仍为 3 条。 |
| V6 交互与回归 | 通过 | `verify_browser.py` 在真实 Chromium 中验证 1280 与 390 视口：4 张只读卡片、桌面 2 列/移动 1 列、无横向溢出、标注按钮/保存不跳转；用户在界面完成标记+备注、仅备注、标记+备注+取消标记，刷新后三种状态保留；备注编辑验证 Esc 还原、模拟 503 保存失败后错误提示且草稿保留、Ctrl+Enter 重试保存成功；只读身份无写入按钮、只看到自己的反馈且看不到 owner 备注。标注操作区不调用模型；旧表格/Builder/Dataset/Panel/Page 回归通过。 |
| V7 独立会话 | **未完成（待真实外部会话）** | 已有确定性公开 HTTP 双会话回放（6 个独立客户端、无共享内存历史、仅公开入口、脱敏报告）和浏览器交互证据；但回放由脚本执行，不等同于宿主中两个真实外部模型会话。真实外部会话需按计划另行执行并保存脱敏轨迹、失败/重试、人工介入、调用数和可获得的 Token 数据。 |

## 验证命令与结果

```bash
PYTHONPATH=/home/redfeng/.local/loomind-dev-deps:. python -m pytest -q \
  tests/test_r4_project_organization.py tests/test_r4_annotations.py \
  tests/test_r4_collaboration.py tests/test_builder_minimal.py \
  tests/test_builder_patch_and_d2.py tests/test_dataset_operations.py \
  tests/test_panel_editor.py tests/test_page_system.py tests/test_r3_e1_acceptance.py
# 结果：64 passed（其中 R4 三个测试文件 13 passed）

cd web && npm run build
# 结果：清单一致性、TypeScript 与 Vite 构建成功（170 modules）

PYTHONPATH=/home/redfeng/.local/loomind-dev-deps:. python examples/r4/dual_session.py \
  --output examples/r4/dual-session-sample.json
# 结果：R4 dual-session replay OK；34 HTTP calls，57182 response bytes，
# ~14296 est. tokens，6 human mutations，2 agent mutations，0 model calls

PYTHONPATH=/home/redfeng/.local/loomind-dev-deps:. python examples/r4/verify_browser.py
# 结果：1280 R4 V1-V6 browser checks OK；390 R4 V1-V6 browser checks OK
```

R4 三个测试文件分别覆盖：`test_r4_project_organization.py` 4 项（A1、A2、MCP/HTTP/SDK 一致性、跨项目与未归属绑定拒绝）；`test_r4_annotations.py` 5 项（C1 存储与冲突/重试/失效、权限与撤权、按来源批量读取；C2 HTTP 会话身份与标注接口）；`test_r4_collaboration.py` 4 项（B1 同步、B2 卡片隔离、组合闭环重试、V2 发布后建规失败恢复）。

双会话报告：`docs/acceptance/r4/dual_session_report.json`（脱敏：不记录 token 与请求体，不返回受限 canary，不在会话间传内部 ID）。副本：`examples/r4/dual-session-sample.json`。

浏览器截图：`docs/acceptance/r4/screenshots/workspace-1280.png`、`workspace-390.png`（owner 操作后）、`readonly-1280.png`、`readonly-390.png`（只读身份）。

## 夹具、身份与数据影响

- 测试均使用 `tmp_path` 隔离工作区和合成数据；示例在 `examples/r4/product-workspace/`，不含凭据或实例产物。
- 身份覆盖：人类管理员（cookie，含 `*` 或项目级 grant）、受限 Agent（`project:<slug>` + 指定 dataset）、仅数据权限 Agent、只读助手、写权限 Agent（需 claim）、撤销授权后的同一主体。浏览器只读验证使用 `legacy:reader`（只读页面令牌），因为首版日常受限 Agent 的 `/api/v1/pages` 返回 403，页面交互由拥有主体会话的用户完成。
- 数据影响：项目 `extra.organization` 纳入版本化规则；App `app.json` 与 Dataset `schema.json` 增加可选 `project_slug`、`match_by`、`sync`；DB 新增 `annotations` 独立表和请求幂等/事件记录；页面配置增加 `RecordTable` 的 `display: "cards"`、`card`、`readonly`、`annotations` 可选字段；前端产物 `loomind_bench/webdist/` 已重建。
- 恢复：上述均为可选字段或新增表，不迁移旧数据；回退工作树改动并重跑既有回归即可恢复旧行为，测试与示例不写入真实工作区。
- 浏览器验收期间修复：`AnnotationControls` 在保存失败时因服务端乐观回显回滚清空草稿；现编辑态不再被服务端回显覆盖，失败后保留输入并可重试（已在 1280/390 浏览器用例中验证）。

## 未测项与下一步

1. 在真实宿主中准备两个互不共享历史的外部会话，按 [R4 验收脚本](../../r4-development-plan.md#acceptance) 第 1–3 步执行 V7，只提供用户原话、正常项目入口与公开 Skills；保存脱敏轨迹并补记本文件。
2. 真实外部会话通过后，再确认 V1–V7 全量签收并进入 R4.2（第二项目复用与隔离）。
3. 未覆盖：标注控件未单独做 jsdom/组件单测（由真实 Chromium 交互覆盖失败保留草稿与键盘操作）、多人并发标注写入、非桌面/移动断点以外的设备浏览器、生产部署与发布流程。
