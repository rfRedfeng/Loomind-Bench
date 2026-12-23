# R4.1 验收记录

日期为 2026-12-23。
R4.1 基线为 `5792b42`，基于 R3 `0a84dff`。

## 结论

R4.1 的 V1–V7 均有通过证据。单独检出的基线通过 13 项测试和 34 次公开 HTTP 调用的确定性回放。真实宿主补验使用 DSH 0.3.0-rc.2、两个独立工作区与会话、单独的建规和日常凭据、真实浏览器，以及启用鉴权的合成数据。生产环境与实际用户数据未参与。

| 单元 | 状态 | 实现与验证入口 |
|---|---|---|
| A1 规则维护 | 通过 | `loomind_bench/core/project_organization.py`（新）、`business_ops/projects.py`；`tests/test_r4_project_organization.py` |
| A2 项目发现 | 通过 | `builder.py`、`agent/mcp.py`、`web/builder_api.py`、`sdk.py`；`tests/test_r4_project_organization.py` |
| B1 业务同步 | 通过 | `operations.py`、`datasets.py`、`builder.py`、`schemas.py`；`tests/test_r4_collaboration.py` |
| B2 卡片表达 | 通过 | `builder.py`、`RecordTable.tsx`、`records.css`、两份组件清单；`tests/test_r4_collaboration.py`、浏览器验收 |
| C1 标注操作 | 通过 | `business_ops/annotations.py`（新）、`db.py`、`resources.py`、`business_ops/__init__.py`、`common.py`；`tests/test_r4_annotations.py` |
| C2 批量读取与权限边界 | 通过 | `web/data_api.py`、`hooks/useAnnotations.ts`、`hooks/useSessionActor.ts`、`page-system/annotations.ts`；`tests/test_r4_annotations.py`、浏览器验收 |
| C3 标注交互 | 通过 | `web/src/components/AnnotationControls.tsx`；`tests/test_r4_annotations.py`、浏览器验收 |
| D 会话接续与公开入口 | 通过 | 两份 Skills、`examples/r4/`、`dual_session.py`、`verify_browser.py`、`docs/acceptance/r4/dual_session_report.json` |

## V1–V7 证据

| 编号 | 结论 | 证据 |
|---|---|---|
| V1 项目与规则 | 通过 | A1/A2 用例 4 项通过：缺失规则返回 `organization_missing`，未知项目 404、无权 403；expected_revision 陈旧写入 409 且保留原值；普通 `update` 不能直写 `extra.organization`；项目进展不使规则缓存失效；维护后 revision 1→2。双会话回放步骤 3–4、12、17–18 覆盖新会话发现、已知版本精简和规则更新。 |
| V2 确认与恢复 | 通过 | `test_r4_collaboration.py` 覆盖确认前仅预览、发布重试同 request_id 不重复建应用；`test_v2_publish_then_failed_rule_write_recovers_without_duplicates` 模拟发布后规则写入失败（陈旧版本 409），重读后重试成功，只有 1 个应用目录、1 条区域和 1 个目标。 |
| V3 增量同步 | 通过 | B1 与组合用例覆盖零/一/多匹配、`ambiguous` 不写、仅改变更字段、同 request_id 重放、异参 409 `idempotency_conflict`、陈旧更新 409 `revision_conflict`、事件只在真实变更时发布。双会话回放将 `rec-0002` 更新到 revision 2（`summary`、`next_step`），重放保持同一 ID/版本，记录总数保持 4。 |
| V4 人工反馈 | 通过 | C1 用例覆盖标记、备注、同时更新、取消标记保留备注、冲突、幂等重试、删除重建失效、来源替换（`replaced`）、来源更新版本差、重启后持久化。双会话回放 3 条反馈均可找回：候选已标记+备注、已实现仅备注、风险取消标记后保留备注；来源更新后备注仍在；第二会话完整发现最新规则（revision 2）并定位 `rec-0002` 更新到 revision 3，标注仍保留。 |
| V5 访问边界 | 通过 | C1/A2 用例验证无权、撤权、跨项目绑定、未授权来源、普通 Agent 只读/不可写。双会话回放：只读助手可读反馈但写返回 403 `Write token required`；仅数据权限 Agent 读写标注均 403；跨项目发现 403；未授权数据集 403 且未返回受限 canary；跨项目绑定 409 `ownership_mismatch` 且规则不变；被拒尝试后源标注仍为 3 条。 |
| V6 交互与回归 | 通过 | `verify_browser.py` 在真实 Chromium 中验证 1280 与 390 视口：4 张只读卡片、桌面 2 列/移动 1 列、无横向溢出、标注按钮/保存不跳转；用户在界面完成标记+备注、仅备注、标记+备注+取消标记，刷新后三种状态保留；备注编辑验证 Esc 还原、模拟 503 保存失败后错误提示且草稿保留、Ctrl+Enter 重试保存成功；只读身份无写入按钮、只看到自己的反馈且看不到 owner 备注。标注操作区不调用模型；旧表格/Builder/Dataset/Panel/Page 回归通过。 |
| V7 独立会话 | 通过 | 第一真实会话完成提案、调整、经确认发布、规则写入和同步。用户浏览器留下反馈并调整规则。新会话自主取得最新规则与反馈，经确认更新原候选条目。详见下方补验记录。 |

## V7 真实宿主补验

2026-12-23。两次会话使用不同的隔离宿主工作区和会话历史。模型仅收到公开 Skills、项目入口及合成需求，未提供预制 Builder 声明、内部记录 ID 或第一会话的聊天记录。

| 过程 | 核验结果 | Loomind MCP 调用 | 响应字节 | 宿主总 Token |
|---|---|---:|---:|---:|
| 会话一提案 | 发现待建规项目与可复用数据集，输出卡片预览。正式应用与数据保持为空 | 15 | 16,954 | 146,033 |
| 会话一调整 | 按用户要求更改页面标题，重新预览。正式应用与数据保持为空 | 1 | 666 | 48,969 |
| 会话一获确认 | 认领、发布一个应用、保存规则第 1 版，写入三条独立信息并释放认领 | 21 | 21,871 | 1,079,177 |
| 用户操作 | 测试操作者用 Chromium 标记并备注候选、仅备注已实现功能、标记再取消风险并保留备注。重启后读回三条反馈，授权维护身份把区域用途更新为第 2 版 | 0 | — | 0 |
| 会话二反馈 | 全新宿主主动发现第 2 版规则，读回并复述三条备注。记录保持不变 | 10 | 22,195 | 87,610 |
| 会话二讨论后更新 | 只改用户确认的候选条目的下一步。原 ID 不变，版本加一，候选状态及另外两条记录保持原值。三条人工备注、标记状态和标注版本完全一致 | 5 | 8,374 | 92,221 |

成功轮共 **52 次 Loomind MCP 调用**，返回 **70,060 字节**。Token 为宿主报告值，包含缓存读取，不能直接换算为费用。模型自行恢复了声明字段、版本和授权错误。第一次尝试缺少现有 `claims` 授权，应用发布后未能保存规则。重试仅为建规身份补足权限。成功轮在第一会话发布并释放认领后保留合成快照，随后在快照上完成真实浏览器和独立第二会话，修正了验证脚本将只读发现元数据混入规则写入的问题。人员只扮演用户完成确认、浏览器反馈和规则调整，未向第二会话提供内部标识或调用答案。证据保留上述脱敏摘要。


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

## 未测项

未覆盖多人并发标注、其他设备浏览器、生产部署和发布流程。标注控件的失败保留草稿与键盘操作由真实 Chromium 验证。跨项目复用与隔离结果见 [R4.2 验收](r4.2.md)。
