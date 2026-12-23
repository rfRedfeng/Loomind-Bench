---
name: loomind-page
description: 判断需求是否适合 Bench，按最小改动组合 React 面板、绑定真实数据、维护布局或开发可信 TSX 组件。
---

# 面板搭建与维护

## 先决定是否值得做成面板

按用户要完成的事选最短路径。已有明确授权时不重复询问。

| 用户需求 | 首选做法 |
|---|---|
| 查一次数字、写一篇说明、临时分析 | 直接回答、交付文件或更新已有记录。避免为一次操作安装插件 |
| 反复看同一指标 | 在现有页加一个标准组件，复用已有数据 |
| 经常同时查看多项数据或开展同一操作 | 组合一个可编辑的 React 页面，保留已有入口 |
| 数据来自独立工程 | 优先连接已有只读接口。确认刷新频率与来源，缺少适配才补采集器 |
| 专业编辑器、长时任务、设备实时控制 | 建议由原工程负责执行，Bench 展示结果和跳转。若要扩大到控制，先说明影响并确认范围 |

例子：用户想看上个月的开支，先提供汇总。若希望每个月持续跟踪，建议复用现有页增加趋势图。用户已明确要面板时按请求做最小版本。

## 先描述应用，再选择当前可用工具

用户明确要可持续使用的应用时，先明确数据、视图、操作与绑定。按[构建协议](../../docs/architecture-2026-12-09/README.md#builder)只描述业务关系与必要差异。优先使用已有授权来源，否则在可用时由最小 Core 提供集合。优先选择[功能组件](../../docs/architecture-2026-12-09/README.md#functional)，让程序补齐搜索、表单、校验和刷新。只说明业务角色、来源与所需动作，不手拼基础控件。布局只表达顺序、分组和重要性，默认自然高度，不生成坐标和双端布局。修改时保留旧 ID、用户布局与记录，总览引用已有视图。

先核对宿主实际暴露的工具。支持 Builder 时，创建应用用 `loomind_app(action="preview", spec=…)`，修改前用 `action="discover", app_id=…` 获取视图 ID 和 config_revision，再用 `action="preview", mode="patch"` 传 expected_revision 与 operations。核对影响和授权后用 `action="publish"` 提交 plan_id 与 request_id，网络重试沿用同一请求 ID。缺工具时先检查服务版本、连接和授权，不对托管页直接改文件。缺少持久写入或必要交互时说清缺口与可用范围，不能把只读样例称为应用。交付时验证断开 Agent 后仍能操作、刷新、读回。

## 应用声明与修改速查

- 创建 `spec` 为对象：`{"id": "应用ID", "label": "显示名", "purpose": "用途", "route": "/路径", "views": [...], "pin_to_overview": ["视图ID"]}`。`id` 省略时由名称派生，`route` 省略时用 `/<id>`；已有页面不能重复创建。
- `views` 每项至少含 `id`、`type`、`source`。来源用 `dataset.<数据集ID>` 复用已有集合，或用已发现提供方的 `capability_id`（可带 `params`）；旧用量兼容可写 `usage:projection:<key>`。可用类型与动作：
  - `TaskList`：需标题与布尔完成字段（按角色推断；歧义时在字段声明 `roles` 或用 `title_field`/`completed_field`），支持 `default_filter`（如 `{"completed": false}`）与 `actions`（`create`/`update`/`delete` 子集，只给确实需要的动作）。
  - `Metric`：提供方只读指标或数据集聚合（`op`: `count`/`ratio`/`sum`/`avg`，`field`、`label`、`unit` 按需）；`actions` 仅 `read`。
  - `RecordTable`：表格，可设 `columns`、`default_sort: [{"field": "字段", "dir": "asc"|"desc"}]`、`limit`（1–100 的返回条数，用于最近 N 条）、`actions` 子集（只读可省略或 `[]`）与只读卡片模式 `display: "cards"`（可配 `card: {title, tags, subtitle, meta, footer, metadata, linkTo, columns}` 字段映射及 `readonly: true`）；卡片复用查询、筛选、排序和分页。只读卡片默认显示人工标记/备注操作区，可用 `annotations: false` 关闭；反馈只在当前页面授权可见，操作区在卡片外，不触发跳转。
  - `MasterDetail`：主从集合，`child_view` 指定子集合 `source`、`ref_field`、`text_field` 与 `actions`。
  - `KanbanBoard`：需枚举分栏字段（`group_field`）和标题字段；`ChartCard`：只读分组聚合（`chart` 或 `group_by`/`metric_op`）。
- 修改 `mode="patch"` 时传 `app_id`、`expected_revision` 与 `operations`：`add`（`view` + `position`）、`move`（`target` + `position`）、`update`（`target` + 允许字段，如 `heading`/`actions`/`columns`/`default_sort`/`default_filter`/`limit`/`params`/`display`/`card`/`readonly`/`annotations`）、`remove`（`target`）。`position` 为 `first`、`last`、整数或 `{"before"|"after": "视图ID"}`。修改只改声明指定字段，保留其他视图、来源、记录与 ID。
- 项目归属与规则：创建或修改项目应用/数据时沿用已确认的 `project_slug` 归属，不能把来源绑定到别的项目。先用 `loomind_app(action="discover", view="project", project_slug=…)`（HTTP `GET /api/v1/builder/discover?view=project&project_slug=…`，SDK `builder.discover(principal, view="project", project_slug=…)`）读取项目规则与当前主体可见区域；可带 `known_revision` 与上次返回的 `organization.authorization_signature`（`known_authorization`）以减少重复内容，但权限变化后不得继续信任旧缓存。缺规则时返回 `organization_missing`，按项目维护流程保存经校验的 `version`/`purpose`/`areas`/`sync_rules` 后再发现；无权或跨项目绑定必须拒绝，不能当作空项目重建。
- 发布前检查预览返回的差异、`affected_pages`、`reused_capabilities`、`permissions_required` 与 `warnings`；发布返回 `request_id`、配置版本与新 `config_revision`。失败或冲突时重新读取后再预览，不能绕过校验。

## 建之前

目录预算按紧凑 UTF-8 JSON 计算，外层 MCP 报文另计。续页保留原筛选条件，使用返回的 offset。遇到 budget_too_small 时按 min_bytes 调整或收窄范围，不原样重试。detail_required 表示只返回了摘要，绑定前按 ID 读取契约。即使当前页只有一项，也要检查 selection_required 和总数。

1. 先按用途寻找可复用能力。目标明确时只读对应契约，未知时用 `loomind_app(action="discover", view="catalog")` 获取已授权能力的紧凑自描述目录（含内容说明、字段角色、单位/时间口径与读取入口），再按需传 `capability_id=...` 下钻单项契约（无参调用保留兼容目录）。仅询问或读取现有数据而不要求持续展示时，直接用 `loomind_data` 读取结果，不建页面。用 `loomind_data` 的 describe、read 核对来源、字段角色、引用、时间口径和授权。来源有歧义时让用户选，不自行合并。只凭语义相似不能执行写入。支持跨来源组合页面（如 `TaskList` 配 `default_filter`、`Metric` 绑定提供方能力或旧 `usage:projection:<key>`、`pin_to_overview` 固定到总览，以及 `mode="patch"` / `rollback` / `delete`），发布与总览引用均在服务端按来源契约与授权原子校验。
2. 绑定 Metric 到提供方能力时，只使用目录或契约中声明的 `capability_id`/来源、`params`、`unit` 与 `time_window`；参数先按声明校验，预览会列出复用来源、作用范围、单位、时间口径、写入与总览差异。旧 `usage:projection:<key>` 与 `source="usage"` + `projection` 仍按兼容边界读取；任何来源在未安装、停用、无权、过期或采集失败时都要报告原状态与原因，不得猜测单位、改动时间口径或静默换到累计值/其他来源。
3. 用一句话说明建议、数据来源和会改什么。仅在缺少关键选择或超出授权时停在预览。对新增外发、公开发布、覆盖原件、扩大权限、启用第三方代码或实际设备动作，列出对象、影响和恢复办法，等待明确授权。无权限时不能靠口头同意绕过服务端。
4. 不让普通用户选择框架、表名或 JSON 路径。默认保留原布局与数据，技术细节由工具处理。只需要展示就不增加写入口。单指标读取只取所需能力（`loomind_data` 传 `capability_id`/`local_id` 与已声明 `params`），不拉整份采集历史。

## 总览卡片实例

- 先用 `loomind_app(action="discover", view="overview")`（HTTP `GET /api/v1/builder/overview`，SDK `builder.overview()`）读取 `revision`、`instances`、`legacy_cards`、`legacy_components` 与当前主体可见的 `available_cards`；不要猜测视图或实例 ID。
- 用 `loomind_app(action="preview", mode="overview", expected_revision=…, operations=[…])` 预览；操作支持 `add`（`target_app`/`target_view` 或 `target="app.view"`，可选 `instance_id`、`heading`、`params`、`width` 为 `third`/`half`/`full`、`hidden`、`position`）、`update`、`remove`、`move`/`reorder` 与 `migrate_legacy`（按 `component_id` 逐块，或 `all=true`）。发布走原有 `loomind_app(action="publish", plan_id=…, request_id=…)`，先说明差异再确认。
- 同一视图可建多个实例，`params` 合并到源视图默认参数后由提供方校验；改变一个实例参数不影响其他实例或源视图。需要同时改源视图和总览时，在 `mode="overview"` 预览中传 `source_patch`，检查两处差异后一次原子发布；失败或版本冲突不部分生效。
- 实例按语义顺序与宽度偏好自动排版，不要求用户填写坐标。旧固定组件保持原布局；旧 ViewRef 卡片仅在显式 `migrate_legacy` 后迁移，并保留隐藏与宽度偏好。`remove` 只移除总览实例，不删除源视图、数据或来源；停用/卸载保留配置与引用，恢复后按原 ID 读取，撤权立即隐藏并返回无权。

增量变更用[局部指令](../../docs/architecture-2026-12-09/README.md#patch)表达。缺少批次提交能力时，不要将多次独立写入描述成可整体撤销的操作。出错只修复失败项，重新校验整组差异。日常勾选、提交和刷新必须能脱离 Agent 执行。

## 保护页面用途

个人总览可以自由组合。改插件业务页前列出必须保留的主要任务，检查两种断点、必要输入、选择与详情联动、确认和取消。禁止把仅隐藏某屏变成全局删除。改动会使原入口不可用时，先推荐保留原页并另存视图。用户明确需要空白自建页时允许清空。不要把 HTTP 200 当作页面任务仍能完成的证据。参见[已复现的四种失效](../../docs/architecture-2026-12-09/README.md#editing)。

## 最小开发顺序

- 仅改数据用原业务操作。以下兼容路径只适用于非 Builder 托管页。已有页面加组件时，`loomind_page_component` 的 revision 取当前 config_revision。binding 使用相对页面数据的输入路径，例如 `{"data":"/items"}`。布局用 layout_revision，页面数据用数据 revision。冲突后重新读并比较，禁止强写。
- 仅在需要非托管页面且有本地工作区权限时用 CLI。MCP 组件修改工具只作用于已有页面。命令示例使用新 ID，执行前替换配置路径。
- 先用标准清单中的组件与默认布局。page.json 定义用途、Schema 与组件，binding.json 映射输入，layout.json 管位置。data.json 用于文件模式或动态页初值。线上已有保存值优先读取 PageStore。不能将演示数据包装成实时连接。
- 数据不匹配时先补最小投影。确有标准组件无法实现的交互才增加一个可信 TSX 组件。使用 instance/components/<Type>/component.json 和 index.tsx，沿用宿主 React、主题与受控读写。声明输入、属性和尺寸。禁止另起 HTML 页面、整页 JSX、独立应用或在组件内保存令牌、直连数据库。
- 参考[页面接口](../../docs/page-system.md)。只使用当前安装版本提供的命令。

```bash
loomind page new notes --label 笔记 --config instance/site.json
loomind page check notes --config instance/site.json
loomind layout check notes --config instance/site.json
```

## 验收

用授权样本核对一条源数据与显示值，验证刷新、无数据、断连、越权、窄屏和布局重载。写入只在允许的测试范围内验证，读回同一 ID 和新版本。使用只读卡片时核对桌面与窄屏列数、筛选排序、按钮不误跳转，以及标记/备注在刷新、重启和撤权后的状态；受限 Agent 只读授权不能修改反馈。自定义组件另跑 `loomind component build <Type> --config instance/site.json`。静态包仅作 React 离线查看，选中页可能含全部字段。交付说明打开路径、来源、可编辑范围、撤销方法和未测项。
