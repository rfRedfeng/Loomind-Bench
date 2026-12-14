# Loomind-Bench P0 · R1 设计规格与核验

`LB-P0-R1-SPEC-2026-12-14` · 状态：**产品范围冻结，工程方案有条件通过，尚未实现** · 基线：[统一架构](architecture-2026-12-09/README.md) · [页面交付标准](requirements-page-system.md)

[分步实施计划与验收证据](p0-r1-plan.md) · 下文接口为目标契约。当前实现以源码和已运行测试为准。

本规格冻结 `P0（R1a → R1b → R1c）` 的最小工程设计，所有接口与数据结构均直接服务于 [R1 三项黑盒验收](architecture-2026-12-09/README.md#acceptance)，不引入 P1/P2 远期抽象。

---

## 1. 目标边界与评审结论

**结论**　保留声明式应用、功能组件、局部修改和总览引用。先用一条待办贯通构建与运行，再扩到长文和进度。纯文件存储便于携带和保留 Markdown，但必须自行承担锁、回执、崩溃恢复和引用一致性。三项用户任务本身不要求改存储引擎。先验证文件方案，验证不通过时暂停扩展，比较 SQLite 事务托管与独立文件来源的成本，另行修订决策。不可静默切换写入来源。

| 核验点 | 现有代码证据 | 本次收紧 |
|---|---|---|
| 文件提交 | [page_txn](../loomind_bench/core/page_txn.py) 的 FILES 只有 page、binding、layout，_atomic_write 采用 write_text 和 replace | 复用锁与恢复思路。数据集、应用声明和跨目录发布另做提交边界验证，不宣称已有 fsync 或跨目录原子性 |
| 请求与权限 | [DataOperationRequest](../loomind_bench/core/schemas.py) 禁止额外字段，[操作层](../loomind_bench/core/operations.py) 和 [HTTP](../loomind_bench/web/data_api.py) 分别判断读写 | 查询参数放现有 data 对象，统一决定 aggregate 的只读语义，MCP 和 HTTP 对照测试 |
| 页面发现 | [scan_pages](../loomind_bench/core/page_files.py) 扫描 page.json，内置 [projects](../loomind_bench/page_system/pages/projects/page.json) 已占用 /projects | 新应用 ID 与路由检查冲突，未提交产物不可发现，旧编辑入口不得改编译产物 |
| 事件 | [SSE](../loomind_bench/web/server.py) 入口使用工作空间权限检查，[EventBus](../loomind_bench/core/events.py) 仅进程内分发 | 不放宽全局事件订阅。跨进程和受限凭据用受权版本复查兜底 |

### P0 决策

1. **File-First，新 Core 零 SQLite 依赖**：新建数据集（`instance/datasets/<id>/`）与应用声明（`instance/pages/<app_id>/app.json`）100% 纯文件自洽，**不新增任何 SQLite 表**。此约束只适用于新 Core 的权威数据和恢复，不承诺整个服务可脱离 SQLite 启动。现有 `LoomindDB` 继续服务旧页面 site_kv、既有内置业务资源（`projects` / `actions` / `ideas` / `decisions` / `schedules` / `claims` / `associations`）与采集器兼容运行，未来作为可选存储驱动或可重建索引层。
2. **新建独立数据集优先**：Agent 构建新应用时默认创建独立 Core 数据集（命名空间 `dataset.<id>`），仅在用户明确要求复用且字段契约兼容时才绑定现有内置资源。
3. **`app.json` 单一语义真相源**：Builder 只维护 `app.json`，确定性编译/映射到现有 Runtime 兼容产物；局部 Patch 修改目标应用的语义声明，重新生成兼容产物。涉及总览引用时连同总览配置一并提交，不改业务记录。
4. **前端统一 Action Bridge + 独立状态 Store + 高内聚功能组件**：选中项与未提交草稿按工作空间、主体和视图或记录标识脱离布局树独立保存；全量遵循 [Modern Web 交付标准](requirements-page-system.md)。
5. **P0 明确不做项**：不做插件市场/第三方包热装与 JS 沙箱、不迁移重写旧内置业务表、不做通用表达式/SQL 引擎、不拆 `Model` 向量插件、不提前做万级分片索引。

---

## 2. R1a-1：File-First Dataset 契约与磁盘结构

### 2.1 资源命名与目录隔离

- **资源标识**：`dataset.<dataset_id>`，其中 `<dataset_id>` 匹配 `^[a-z][a-z0-9_-]{0,39}$`。
- **统一接入**：注册到 `OperationService`（[operations.py](../loomind_bench/core/operations.py)），复用 `/api/v1/data/{resource_id}/...`（[data_api.py](../loomind_bench/web/data_api.py)）、MCP `loomind_data` 与 `Principal.resource_grants` 授权体系。
- **物理隔离**：数据存放在 `<instance_root>/datasets/<dataset_id>/`，与 `pages/<app_id>/` 彻底解耦。页面改名、重排、删视图或删应用均不删除数据集。

```text
instance/datasets/<dataset_id>/
├── schema.json       # 契约定义（字段、语义角色、存储形态、允许操作）
├── records.json      # records / documents 形态的条目索引与结构化字段
├── docs/             # documents 形态的独立长文正文（<record_id>.md）
│   └── rec-0001.md
├── entries.jsonl     # append_log 形态的追加日志（每行一条 JSON 记录）
├── receipts.json     # 数据集级幂等回执（30 天 TTL，写入时惰性清理）
├── .lock             # fcntl.flock 目录级排它锁
├── .backup/          # 写入前快照（参考 page_txn 思路）
└── .txn              # 崩溃恢复标记（参考 page_txn 思路）
```

### 2.2 `schema.json` 最小字段契约

```json
{
  "id": "learning_tasks",
  "label": "学习任务",
  "version": 1,
  "storage_kind": "records",
  "fields": [
    {"id": "title", "type": "text", "role": "title", "required": true, "maxLength": 240},
    {"id": "completed", "type": "boolean", "role": "completed", "default": false},
    {"id": "notes", "type": "markdown", "role": "body", "default": ""}
  ],
  "allowed_operations": ["describe", "read", "aggregate", "create", "update", "delete"]
}
```

- `storage_kind`：`"records"`（结构化条目）| `"documents"`（结构化字段 + `docs/<record_id>.md` 独立长文）| `"append_log"`（`entries.jsonl` 追加型日志）。
- `fields[].type`：`text` | `boolean` | `number` | `markdown` | `datetime` | `ref`（需声明 `ref_target`，如 `"dataset.projects"`）。
- `fields[].role`（供 Builder 自动推导视图绑定）：`title` | `completed` | `status` | `body` | `timestamp` | `parent_ref`。

### 2.3 记录结构与长文并发控制

- **`records.json`**：`{"schema_version": 1, "seq": 2, "dataset_revision": 5, "records": [...]}`。每条记录含稳定 `id`（如 `rec-0001`）、独立整数 `revision`、ISO-8601 + 时区 `created_at` / `updated_at`、`fields`。
- **`documents` 形态**：`markdown` 正文写入 `docs/<record_id>.md`（纯 UTF-8），`records.json` 仅存 `body_file: "docs/rec-0001.md"` 与 `body_sha256`。修改结构化字段或追加子集合进度不触碰 `.md`；读取单条记录或写入时校验 `body_sha256`，防止静默覆盖外部编辑。
- **`append_log` 形态**：`entries.jsonl` 每行一条完整 JSON（`id` 如 `ent-0001`、`revision`、`created_at`、`fields`）。P0 仅开放新增、读取和统计，拒绝更新和删除。逻辑追加先用小文件临时重写并替换，避免尾行残缺。序列号和 dataset_revision 由同一提交的 records.json 管理，不用行数生成 ID。
- **幂等与事务**：参考 page_txn 的备份与恢复流程。数据、正文、序列、版本与 receipts.json 同一提交。锁内先恢复、复核权限、查回执，再校验 CAS。按数据集及 (principal_id, request_id) 去重，摘要含操作、对象、预期版本和规范化参数。同键同参在保留期内返回原回执，同键异参 409，参数错误 422。超过 30 天先对账，禁止自动重放。
- **故障边界**：P0 验证本地 POSIX 文件系统，读写均遵守同一把锁。先持久化备份与事务标记，再替换同目录临时文件并同步文件和目录。提交点之前中断恢复旧状态，之后以已提交回执恢复。恢复失败隔离该集合，禁止重建空库。外部编辑器不遵守 flock，哈希只能发现已观察到的变化，P0 不支持同时外部写回。检测到变化保留双方内容并返回冲突。
- **引用**：record ID 由服务端生成，文件定位不得采用客户端路径或跨根符号链接。子进度写入需同时检查父记录可读、存在及目标类型。跨集合锁按稳定 ID 排序，父项有子记录时拒绝删除，不隐式级联。读子项和聚合时也复核父项可见性。

### 2.4 统一操作契约（`OperationService` + `data_api.py`）

| 操作 | 权限 | 必填/主要参数 | 返回与关键语义 |
|---|---|---|---|
| `describe` | `read` | — | 返回 `schema.json` 与当前主体授权交集 `availableOperations` |
| `read` | `read` | 可选 `id`、`filter`、`q`、`sort`、`offset`、`limit` | 传 `id` 返回单条记录（含 `.md` 正文）；列表始终返回真实过滤全集 `total`、`has_more`、`dataset_revision`，严禁用分页长度冒充 `total` |
| `aggregate` | `read` | `op`（`"count"` \| `"ratio"`）、`field`（`ratio` 必填布尔字段）、可选 `filter` | `data_api.py` 将 `aggregate` 归入只读检查；返回 `{count, matched, total, ratio, label, defined}`，禁止任意表达式/SQL |
| `create` | `write` | `request_id`、`data` | 校验字段类型与 `ref_target` 存在性；分配 `id` 与 `revision=1`；提交后发布 `dataset_changed` 事件触发 SSE |
| `update` | `write` | `id`、`expected_revision`、`request_id`、`data`（局部补丁） | 逐条 `revision` CAS；冲突返回 `409` 并附 `current_record` 与 `current_revision` 供前端保留草稿对照 |
| `delete` | `write` | `id`、`expected_revision`、`request_id` | 按记录版本删除并清理所属 `docs/<id>.md` |

---

HTTP POST 与 MCP 的顶层复用 operation、id、expected_revision、request_id、data。查询示例为 `{"operation":"read","data":{"offset":0,"limit":20}}` 和 `{"operation":"aggregate","data":{"op":"count"}}`。P0 限定 filter 为字段等值与授权父引用，q 为声明的文本字段搜索，sort 只允许已声明字段并以 ID 稳定排序。offset 非负，limit 默认 20，范围 1–100。group_by 暂缓。ratio 为真值数除以过滤后总数，空集返回 ratio=null、defined=false，count 仍为 0。所有统计和列表返回 dataset_revision。同一页面遇到不同版本重新读取。写入成功后才通知，不发送正文。权限不足不返回冲突记录或统计。

## 3. R1a-2：前端 Action Bridge、独立状态 Store 与 4 个功能组件

### 3.1 Action Bridge（`web/src/page-system/actions.ts`）

- 统一封装对 `/api/v1/data/{resourceId}/operations` 与 `read` / `aggregate` 的请求。
- 每次用户逻辑提交生成唯一 `request_id`（并在手动重试时复用同一 `request_id` 保证幂等）；自动携带 `X-Loomind-CSRF: 1`。
- 将 `409`（含 `current_record` / `current_revision`）、`403`、`422` 字段错误结构化透传给组件，不吞错、不伪造成功。

### 3.2 独立状态 Store（`web/src/page-system/appStore.ts`）

- 独立于 `PanelCanvas` / `ReadOnlyCanvas` 布局树之外维护，先按工作空间和可信会话分区，再分类索引：
  - `selectedIdByView`：按 appId、viewId、datasetId 存稳定记录 ID；
  - `draftsByRecord`：按 datasetId、recordId 和编辑上下文保存 `{fields, body, baseRevision, dirty, conflict?}`，未保存新项使用独立临时 ID；
  - `pendingByRequestId`：防重提交状态与在途请求标识。
- 组件重排、宽窄屏断点切换或 SSE 后台刷新时，**不丢失未保存草稿，不把甲记录输入串写到乙记录**。

### 3.3 4 个高内聚功能组件

| 组件 | 职责与核心交互 | 关键约束 |
|---|---|---|
| `TaskList` | 新增任务、行内改标题、勾选完成/重开、显式授权后才展示删除、顶部真实进度/总数 | 提交携带 `expected_revision`；冲突保留草稿 |
| `MasterDetail` | 列表选择与详情联动；内嵌 `Document` 长文 Markdown 编辑（只读/编辑切换）与可选子集合 `append_log` 进度历史/追加表单 | 写入场景强制使用稳定 `id`，禁止回退到数组下标；长文与进度分离提交，互不覆盖 |
| `RecordList` + `Form` | 搜索、筛选、真实分页（`total`）+ 基于 `schema.json` 自动推导的原生 `<form>` | 原生 Constraint Validation、`autocomplete` / `enterkeyhint`、长文 `field-sizing: content`、`aria-busy` 防重 |
| `Metric` | 直连服务端 `aggregate`（`count` / `ratio`）展示单一指标或比例 | 显式展示统计口径 `label`；无数据时明确显示未定义/0，不推测百分比 |

全部新组件强制使用 CSS Grid/Subgrid + `@container` 容器查询自适应（冻结 `react-grid-layout` 仅作旧页兼容），非模态浮层用 Popover API，确认弹窗用原生 `<dialog>` + `showModal()`，列表项使用 `content-visibility: auto`，时间戳使用 ISO-8601 + `<time dateTime>` + `Intl.DateTimeFormat`，支持纯键盘全流程操作与 `forced-colors` 焦点环，守住 **INP ≤ 200ms**、**CLS ≤ 0.1**。

---

注销、撤权或切换身份后丢弃对应缓存并拒收旧响应。提交按钮禁用与在途请求表共同防重，aria-busy 只传达状态。RecordList 与 Form 先作为 TaskList、MasterDetail 的共享能力实现。性能数字为验收目标，需记录设备、浏览器、数据量与测量方法。

## 4. R1b：`app.json` 真相源与确定性 Builder 协议

### 4.0 Agent 输入与持久化声明分开

下例可传给 MCP 工具 `loomind_app`。HTTP 创建预览直接 POST `spec` 内的对象到 `/api/v1/builder/preview`，局部修改预览则提交除 `action` 外的顶层字段。字段简写由 Builder 规范化，不能要求 Agent 直接生成 4.1 的持久化文件。

```json
{
  "action": "preview",
  "mode": "create",
  "spec": {
    "label": "待办管理",
    "collection": {"label": "待办", "fields": {"title": "text", "completed": "boolean"}},
    "views": [{"type": "TaskList", "actions": ["create", "update", "delete"]}]
  }
}
```

创建时可省略应用 ID（按标题生成，同名冲突需另给 ID）、单集合 ID（沿用应用 ID）、视图 ID（按初始顺序生成并持久化）。单来源可省略 source。多个集合用局部别名声明，视图与父引用显式指定别名，程序解析实际 ID。title 和 completed 仅在契约唯一匹配时推导角色。动作列表表达意图，不代表获得权限。删除能力须在预览中单列并遵守授权。物理布局、路由避让、保护规则和自动绑定由程序负责。预览与发布均返回稳定的应用、视图和数据集标识，供后续修改直接引用。

下面演示从场景二的已发布结果执行场景三。示例标识与版本来自假定的授权读回。discover 支持按 app_id 读取当前版本与可引用的视图、来源短清单。

```json
{
  "action": "preview",
  "mode": "patch",
  "app_id": "project-journal",
  "expected_revision": "app-v3",
  "operations": [
    {"action": "add", "id": "progress-metric", "type": "Metric", "source": "dataset.project_progress", "op": "count", "label": "进度记录数"},
    {"action": "pin_to_overview", "target": "progress-metric"}
  ]
}
```

### 4.1 `app.json`（`instance/pages/<app_id>/app.json`）

```json
{
  "formatVersion": 1,
  "id": "todos",
  "label": "待办管理",
  "route": "/todos",
  "purpose": "管理日常待办事项",
  "datasets": {
    "todos": {
      "mode": "managed",
      "resource": "dataset.todos",
      "schema_version": 1
    }
  },
  "views": [
    {
      "id": "main-tasks",
      "type": "TaskList",
      "source": "dataset.todos",
      "actions": ["create", "update", "delete"],
      "layout": {"group": "main", "order": 1, "width": "full", "height": "auto"},
      "protected": true
    }
  ],
  "user_layout_overrides": {}
}
```

示例是解析后的持久化声明。创建预览另附待建数据集定义，todos 的 schema.id 必须与资源后缀一致。集合字段以 schema.json 为准，app.json 只存引用与预期契约版本。新建默认独立。复用已有数据集或内置资源必须明确指定并验证实际支持的操作。应用、视图、记录和路由各自使用稳定标识，禁止与内置页面、系统路由或其他实例冲突。

### 4.2 确定性编译器（`loomind_bench/core/builder/`）

- 纯函数将 `app.json` + 数据集 `schema.json` + 组件清单展开为兼容现有 Runtime 的 `page.json` / `binding.json` / `layout.json`（一律生成自然流 `columns` 区域，不输出 `grid` 物理坐标）。
- 绑定推导顺序：**显式 `roles` 覆盖 → 来源 `schema.json` 语义角色 → 同类型唯一字段**；存在多个同类型候选时直接返回歧义选项供确认，禁止猜测。
- 校验 D2 核心保护规则：标记 `protected: true` 或插件核心业务槽位不得被空组件/缺必需输入组覆盖。

应用视图绑定只引用授权资源与已声明动作，旧 binding.json 延续页面内指针。功能组件的资源描述由受控运行时解析，禁止把来源正文、凭据或授权缓存编入页面。应用页的旧 /edit、组件、布局、数据替换及 MCP 写入口统一拒绝或转换成同版本 Patch。protected 从可信模板与组件契约继承，不能由请求取消。原有非应用页面保留旧协议。D2 的内置功能页须在共用保存校验器增加可信角色规则，普通自建页仍允许清空。

### 4.3 两步预览/发布与局部 Patch（HTTP `/api/v1/builder/...` + MCP `loomind_app`）

1. **`discover`**：按当前主体授权返回可用数据集、兼容内置资源与功能组件短目录。
2. **`preview`（`mode: "create" | "patch"`）**：在内存副本中执行，**零磁盘写入、零真实数据集创建**。
   - `patch` 仅支持：`add`、`move`（`first` | `last` | `before` | `after`）、`update`、`remove`、`pin_to_overview`、`unpin_from_overview`。
   - `remove` 级联清理关联视图中的孤儿绑定、选择依赖与总览 `ViewRef`（绝不删除底层业务数据）。
   - 整批按顺序在副本上应用并校验最终态，任一项失败则整批拒绝，返回 `failed_index`、`code`、`field`、`alternatives`、`current_revision`。
   - 预览不得创建目录、锁文件、业务回执或写入数据。建议返回绑定主体、工作空间、操作差异、版本摘要与有效期的签名计划，或采用进程内不透明句柄并明确跨进程需重新预览。计划不携带令牌或业务正文。
   - 校验通过返回短期一次性 `plan_id`、变更摘要、新建/复用数据集清单与新增权限提示。
3. **`publish(plan_id, request_id)`**：重验当前主体权限、计划有效期、`expected_revision` 与 `request_id` 幂等；采用下述可恢复发布流程，不直接用原 page_txn 提交跨目录变更。

**发布不变量**　计划标识不能授予权限。创建新集合需明确的工作空间创建权限，受限凭据不得因新建自动获得其他集合授权。写权限只对指定资源生效。每次调用复核当前主体与授权，同请求重试先查已提交回执，再判断计划是否已消费。已消费计划换请求 ID、计划过期、应用版本或引用来源契约改变均须拒绝并返回重新预览提示。

**P0 候选实现**　同一工作空间串行发布，预览记录目标应用和总览预期版本。锁内复核，先在扫描目录外暂存，持久记录变更清单、旧版本、请求摘要及由本次创建的目录。应用、衍生文件、总览引用和发布回执作为同一批次切换。所有读入口只看已提交版本，恢复前不得扫描半成品。崩溃时按提交标记完成或撤回，禁止删除既有数据集。单个文件 replace 无法提供该保证，必须先通过故障注入再接真实写操作。

---

## 5. R1c：最小总览视图引用（Overview `ViewRef`）

- 总览支持引用实例：`{"id": "ref-progress", "type": "ViewRef", "target": {"app_id": "project-journal", "view_id": "progress-metric"}}`。
- 总览不存业务副本；渲染时实时按 `(app_id, view_id)` 解析目标视图与统计口径，并**实时复核当前主体对底层数据源的读权限**——撤权立即清空并隐藏内容，不泄漏旧值。
- 禁止引用自身、其他 ViewRef 或未获授权的目标。移除已被引用视图须在预览中列出受影响的总览实例，缺少总览写权限时整批拒绝。
- 移除总览 `ViewRef` 仅修改总览配置，不影响原应用页与数据集；底层数据集触发 `dataset_changed` 时，SSE 提示原页与总览重新读取。受限客户端、跨进程写入或断线时，按授权重新读取版本，不能通过共享事件广播敏感标识。

---

## 6. R1 三项黑盒验收映射（零专用分支）

| 用户原话 | 通用能力声明组合（均走 `loomind_app` 预览 + 发布） |
|---|---|
| 1. 帮我创建一个待办管理页面 | 新建 `dataset.todos`（`storage_kind: "records"`，`title`/`completed`）+ `TaskList`（`actions: ["create", "update", "delete"]`） |
| 2. 帮我创建一个项目管理页面，支持长篇介绍和进度记录 | 新建 `dataset.projects`（`storage_kind: "documents"`，`title`/`intro` 独立 `.md`）+ `dataset.project_progress`（`storage_kind: "append_log"`，`project_id: ref(dataset.projects)` + `recorded_at` + `note`）+ `MasterDetail`（含内嵌 `Document` 与进度子视图） |
| 3. 帮我修改项目管理页面，增加进度统计，并将其放入总览 | 对场景 2 返回的应用 ID（如 `project-journal`，避开内置 `projects`）提交局部 `patch`：`add` `Metric(source: "dataset.project_progress", op: "count", label: "进度记录数")` + `pin_to_overview` |

---

## 7. 实施顺序与退出条件

执行 [P0 分步计划](p0-r1-plan.md)。先验证文件提交与跨端契约，再以待办打通最小构建发布链，随后补长文、进度、统计和总览。R1a、R1b、R1c 是交付范围，允许先做 R1b 的最小构建路径以验证 R1a 的真实用户操作。每步需保留测试证据，不能把旧测试数量当作新功能通过证明。
