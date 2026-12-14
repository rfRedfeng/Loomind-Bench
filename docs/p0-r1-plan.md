# P0 · R1 分步实施计划

2026-12-14 · 对应[设计规格](p0-r1-spec.md)和[三项产品验收](architecture-2026-12-09/README.md#acceptance)。本文件只编排工作与验证，接口以规格为准。三条 R1 流程已有实现。性能和真实 Agent 成本仍需单独测量。

## 本地复验

在仓库根目录运行。新环境需 Python 3.11+，先执行 `python -m pip install -e '.[dev]'`。随仓库提供 React 构建，无需另开前端服务。

```bash
PYTHONPATH=. python examples/r1/demo.py
```

脚本在新临时目录生成独立凭据，通过进程内 MCP 工具 `loomind_app` 执行发现、三次预览和发布。用终端显示的 **Web 用户令牌** 在 <http://127.0.0.1:8149/todos> 登录。换端口可加 `--port 8150`。请勿分享终端令牌或 site.json。

1. **待办**。新增一条，修改标题，勾选后完成率为 100%，重开后为 0%。取消删除应保留记录，确认删除后刷新仍为空。
2. **项目手记**。在 `/project-journal` 新建甲、乙两个项目。给甲保存多段 Markdown，追加一条进度。切换到乙不应看到甲的介绍或进度。刷新后回到甲，内容应完整保留。
3. **总览**。另开 `/overview` 并排查看。给乙追加一条进度，项目页和总览均应显示“进度记录数（共 2 条）”。统计的是进度条数。将视口缩到 390 像素，仍能新建项目。
4. **重启**。Ctrl+C 停服，用 `python -m loomind_bench serve --config /实际目录/site.json` 打开终端显示的配置并检查数据。再次运行 demo.py 默认创建新实例。需要保留目录时首次传 `--out instance/r1-demo`，已有目录会被拒绝。

### 身份与授权

| 凭据 | 用途 | 验证要求 |
|---|---|---|
| `auth.user_token` | 唯一 Web 登录令牌 | 用户可管理工作台、读写并确认操作。浏览器保存签名 HttpOnly 会话，刷新和新标签页无需再次输入。退出后要重新登录 |
| `auth.read_token` 或 Agent 的 `role=read` | AI 读取授权内容 | 拒绝写入和网页登录 |
| Agent 的 `role=write_only` | AI 对明确列出的单个或多个数据集执行其支持的写操作 | 拒绝通配授权、读取、统计和构建。成功仅返回回执，版本冲突不回传记录正文 |
| Agent 的 `role=write` 或旧 `auth.write_token` | 需要读取声明、版本并修改的 AI | 保留原有读写语义，不能登录 Web 或代替人确认。修改总览另需 `page:overview` 或全局授权 |

启用鉴权需 `auth.enabled=true`。演示默认已开启，`agents.inbox` 只写 `dataset.todos`，`agents.builder` 用于构建。AI 通过 HTTP 或远程 MCP 的 Bearer 凭据调用。不要把用户令牌交给 Agent。Web 全权仍遵守版本、CSRF 和数据约束。

### 自动复验

```bash
python -m pip install playwright
python -m playwright install chromium
PYTHONPATH=. python examples/r1/verify_browser.py
python -m pytest -q tests/test_user_session.py tests/test_dataset_operations.py tests/test_builder_minimal.py tests/test_r1*.py
```

浏览器脚本自行启动、关闭并清理隔离实例。1280 和 390 两组均出现 `TaskList OK` 与 `MasterDetail + ViewRef OK` 且退出码为 0 才算通过。它还检查 AI 登录失败、用户会话复用、长文末尾和跨标签页统计。测试使用固定声明调用 MCP，未调用真实模型。故障注入覆盖数据集、页面、回执写入后的中断与重试，尚未验证断电或多进程读者在提交瞬间的完整隔离。

## 为什么调整顺序

原顺序要求先完成四类组件和浏览器闭环，后实现 Builder。这样难以发现声明、真实数据和渲染之间的缺口。调整为先贯通一条待办，再复用同一链路处理长文、进度和总览。每步可单独评审与回退。先保留现有页面和资源，新增能力只在隔离实例验证。

| 顺序 | 交付范围 | 完成后能证明什么 |
|---|---|---|
| 01 | R1a-1 接口与存储验证 | 文件提交与权限策略可以支撑下一步 |
| 02 | R1a-1 记录与双入口 | Agent 和网页操作同一批真实记录 |
| 03 | R1b 最小创建、预览与发布 | 创建应用不需要人工协调页面文件 |
| 04 | R1a-2 待办交互 | 用户需求一通过，断开 Agent 仍可用 |
| 05 | R1a 扩展长文、父子记录与进度 | 用户需求二通过，两项目各自保存 |
| 06 | R1b 局部修改与保护 | 错误指令不影响已发布版本 |
| 07 | R1c 统计与总览引用 | 用户需求三通过，同一来源跨页更新 |
| 08 | R1 整体验收 | 三句需求在同一发行版本可复现 |

## 工作清单

### 01 · 先证明文件方案可恢复

- [x] 对照 core/page_txn.py、core/schemas.py、core/operations.py、core/identity.py 和 web/data_api.py，固定请求样例、读写分类、错误码、应用与集合 ID 规则。定义谁能创建应用和新集合，禁止将现有只读凭据升级为创建者。
- [x] 在临时目录用两个进程竞争同一记录。在备份完成、首个文件替换、回执落盘和提交标记切换前后分别中断，重启后复查内容、序列、版本及回执。检查读取端不能观察到半次提交。
- [x] 明确支持的本地文件系统。验证锁、同步、目录越界、符号链接、损坏文件、空间不足和恢复失败行为。记录样本规模与耗时。（2026-12-14：`test_dataset_txn_recovery.py` + `test_page_system.py` + `test_panel_editor.py` 43 passed；支持 POSIX 本地文件系统 `flock` + `os.replace` + `fsync`，500 条顺序写入+分页读取+比例聚合全流程约 54s，读取与聚合 < 1s）

**退出条件**　成功写入可重试，失败写入不改变可见状态。原有三文件页面事务测试仍通过。若不能做到，停止向上叠加组件，记录 File-First 与 SQLite 托管的实测差异，先修订存储决策。

### 02 · 建立最小记录操作

依赖 01。先做 records，仅支持待办所需字段、稳定 ID、记录 CAS、集合版本、回执、count 和 ratio。

- [x] 接入数据集发现和 OperationService。HTTP、MCP 共用验证，SDK 用已有通用入口。只读 aggregate 在两层权限判定中均可用。保留现有 cookie CSRF 与受限凭据边界。
- [x] 同一测试集从 HTTP 创建、MCP 修改、HTTP 读回。测试只读、无权限、同键异参、更新超时重试、过期版本、撤权后重放、删除再创建不复用 ID。
- [x] 5 条中完成 2 条，分页大小 2 时总数仍为 5，完成率 40%。空集返回未定义比例。统计不能越过资源授权。（2026-12-14：`pytest -q --ignore=tests/test_loomind.py` 107 passed, 7 skipped）

**退出条件**　数据、回执、拒绝结果和事件顺序可复核。失败回退只停用新增分发，不改旧 SQLite 表和旧页面。

### 03 · 打通最小 Builder

依赖 02。优先实现一页、一集合、一种功能组件的通用编译路径。用能力契约测试夹具验证，禁止按页面名称写特例。

- [x] 实现受权 discover、create 预览和发布。预览前后比较目录清单和文件摘要；不创建数据集、路由或锁文件。使用已有 app、系统路由、路径越界、字段歧义、未授权动作作为反例。
- [x] 生成 app.json 和兼容产物。约束编译器输入、默认值、组件版本和排序，同输入重复编译比较规范化结果。Agent 不填写断点坐标、JSON Pointer、SQL 或脚本。
- [x] 计划绑定主体、工作空间和预期版本。验证重复发布只生成一个应用，计划过期或被调换时不提交。模拟发布中断，重启只发现完整版本和已授权集合。（2026-12-14：`test_builder_minimal.py` + `test_page_system.py` + `test_panel_editor.py` + `test_ai_channel_phase_e.py` 44 passed）

**退出条件**　MCP 与 HTTP 均可完成预览、发布和读回。无前端交互前不能宣称场景一完成。旧配置写入口不能绕过 app.json。

### 04 · 场景一，待办应用

依赖 03。前端可在 02 后用契约样本并行开发，验收必须使用实际发布结果。

- [x] 在现有 React 宿主接入动作调用、独立状态存储和 TaskList。表单与列表共享输入校验、提交和错误显示。先实现通用能力，不把完整组件库作为前置。
- [x] 经 Agent 创建待办页。关闭 Agent 后，在桌面和窄屏新增两项、改标题、勾选、重开、删除指定项。刷新并重启，重新连接后通过资源接口核对 ID 和状态。
- [x] 在双会话冲突、重排、切换断点、断网重试中保留草稿。验证键盘、焦点、只读状态与空列表，不把失败写入显示为成功。（2026-12-14：`npm run build && npm run check:theme` 通过；`pytest -q --ignore=tests/test_loomind.py` 112 passed, 7 skipped，含 `test_r1_todo_e2e.py` 全周期验证）

**退出条件**　用户不编辑 JSON 或源码，日常操作无模型调用。失败时恢复上一应用配置，保留已写入记录。

### 05 · 场景二，项目长文和进度历史

依赖 04。将 01 的中断测试扩展到正文文件和追加记录。

- [x] documents 只保留一份正文，校验正文哈希。加载后外部修改文件，再保存应明确报告冲突并保留原件与草稿。append_log 仅追加，验证引用权限、序列和写入中断。
- [x] MasterDetail 用稳定 ID 联动 Document 和进度列表，分开提交。延迟返回项目甲时切换至乙，不覆盖乙的编辑内容。
- [x] Agent 创建独立项目应用，避开内置 /projects。录入两个项目、长篇中文 Markdown 和代码块，分别追加多条带时间记录。比对正文哈希、历史顺序与归属，验证父项被引用时的删除保护。（2026-12-14：`npm run build && npm run check:theme` 通过；`test_r1_scene2_projects.py` + `test_builder_minimal.py` + `test_dataset_operations.py` 8 passed，验证 `project_hub` 独立应用与内置 `/projects` 隔离）

**退出条件**　重启后能查回两个项目全文和各自历史，追加进度不重写介绍，原内置项目不变。记录实际应用 ID 供 06、07 使用。

### 06 · 标准化局部修改

依赖 03，使用 05 的应用验证。先实现 add、move、update、remove。

- [x] 副本中按顺序应用差异，检查角色、权限、来源、选择关系和最终态。用第二条指令失败、过时版本、未知目标、清空必需区域验证整批拒绝与精确诊断。
- [x] 对照[编辑边界审计](architecture-2026-12-09/README.md#editing)的四个反例验证受保护页面。逐一检查整页保存、局部接口、导入与布局路径。旧自建页允许清空，保护规则不得由客户端降级。
- [x] 成功移动只改变目标顺序。检查未修改视图 ID、草稿和布局偏好；回退配置后新业务记录仍存在。（2026-12-14：`pytest -q --ignore=tests/test_loomind.py` 116 passed, 7 skipped，含 `test_builder_patch_and_d2.py` 整批原子拒绝与 D2 四项反例验证）

**退出条件**　失败批次前后的已发布状态一致，不能留下第一条修改。用户只看到可理解的原因和修复选择。

### 07 · 场景三，统计与总览

依赖 05、06。复用同一应用和进度集合，不另建项目样例。

- [x] 单批增加 Metric 与 pin_to_overview。预览显示统计口径和受影响页面。计数单位为进度记录，禁止从自由文本推断完成百分比。
- [x] 对应用与总览同时做版本检查，注入总览并发编辑、引用失效、缺权限与中断，确保两个页面一起生效或均不变。验证 unpin 和移除目标的级联预览。
- [x] 从独立 MCP 进程追加进度，验证原页和总览最终读到同一版本。断开 SSE 后仍能恢复。撤权、注销、过期响应和不可用来源均不得继续显示未授权旧值。（2026-12-14：`npm run check:theme && npm run build` 通过；`pytest -q --ignore=tests/test_loomind.py` 119 passed, 7 skipped，含 `test_r1_scene3_overview.py` 全链路与双页原子/撤权验证）

**退出条件**　移除引用不删除业务数据。验证页面和总览都未复制正文或统计快照，记录刷新延迟与可见范围。

### 08 · 发布前整体验收

- [x] 从新实例重放[三条原始需求](architecture-2026-12-09/README.md#acceptance)。全程仅用标准接口，禁止为场景手写页面、改源码或直接写数据库。Agent、无 Agent、桌面、移动端都留证据。（2026-12-14：`tests/test_r1_full_acceptance.py` 在隔离 `tmp_path` 通过 MCP + HTTP 全程黑盒重放三条需求并验证重启恢复）
- [ ] 记录模型与宿主版本、配置字段数、请求与重试、输入输出 token 或字节、人工修正、完成率和错误隔离。对照旧路径，无法完成的任务标明阻塞点。记录浏览器、设备、列表规模、INP 与 CLS，缺实测不标通过。（说明：API 字节与调用次数已在 `test_r1_full_acceptance.py` 验证 <8KB；已补测无头 Chromium 两档视口，物理设备、INP/CLS 暂缺实测，依规不标通过）
- [x] 执行原有与新增回归、前端构建与主题检查。验证导出包、旧实例读回、配置备份与中断恢复。当前 cli.py 的导出文档白名单未含 p0-r1-spec.md、p0-r1-plan.md 和 requirements-page-system.md，发布前要补齐或移除包内不可达链接。每步附版本、命令、通过/失败/跳过及原因，脱敏保存结果。（2026-12-14：已补齐 `cli.py` 导出白名单并在 `test_r1_full_acceptance.py` 验证 `cmd_export_oss` 全部文档相对链接可达；Python 3.14 离线 `uv` 非遗留集 `pytest -q --ignore=tests/test_loomind.py` **121 passed, 7 skipped**（缺可选 `sqlite-vec`）；遗留集 `pytest -q tests/test_loomind.py` **3 passed, 10 failed**（旧 HTML/17 工具历史差异）；前端 `cd web && npm run check:theme && npm run build` 通过）

## 早期基线与复核命令

本次还用 DataOperationRequest 对照了四个请求。顶层 op 和 limit 均被拒绝，放入 data 后可以解析。这里只验证参数入口，未证明运行时已支持聚合。

2026-12-14 本次在当前未提交工作树、Python 3.14 隔离环境复核非遗留集，**103 通过**。架构稿旧环境未安装 sqlite-vec，记录为 96 通过、7 跳过。保留测试清单与依赖条件，不把固定数量当作验收标准。未运行遗留集、浏览器或新 R1 端到端验收。

```bash
python -m pytest -q --ignore=tests/test_loomind.py
python -m pytest -q tests/test_loomind.py
(cd web && npm run check:theme && npm run build)
```

第二条单独记录历史兼容差异。新增回归进入第一条集合。若新增数据、页面或权限测试失败，不得靠扩大排除范围放行。
