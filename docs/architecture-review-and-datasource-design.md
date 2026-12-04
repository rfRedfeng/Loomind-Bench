# Loomind-Bench 架构评审与「通用数据源」接入设计

| 项 | 内容 |
|---|---|
| 文档状态 | **待评审（Draft）** |
| 基线代码 | `17f954e`（v2.0.0），工作区干净 |
| 评审对象 | 整个 `loomind_bench` 核心包、`plugins/` 采集层、`tests/` |
| 本文目的 | ① 给出可复现的现状基线 ② 指出架构债务及其优先级 ③ 提出「通用数据源接口 + 表 + 插件」的设计供评审 |
| 不含 | 具体实现代码（评审通过后再写） |

> 文中行号基于基线 commit，后续改动会漂移，仅作定位参考。

---

## 0. 摘要

### 0.1 三句话结论

1. **项目最难的部分已经做完了。** `claims` 的租约语义（原子认领、过期清理、阻塞拦截、幂等续租）实现完整且有真并发测试，这是整个系统最不可替代的资产。
2. **当前有 3 个 S1 级缺陷，其中 1 个是「静默成功但产出空包」**：`export-oss` 因为目录名重命名未同步，导出时不报错、不失败，但**产物里没有任何核心源码**。这是本次评审建议的第一优先级。
3. **「通用数据源接口」不是新建架构，而是把既有的一处特例抽干净**：`db.py:989` 那句 `if payload["kind"] == "ideas"` 已经是这个接口的雏形，只是写死在核心、只服务一个领域。抽出 adapter 注册表 + 补一张 `records` 表即可，财务只是第一个使用者。

### 0.2 需要评审拍板的 9 件事

见第 7 节（D1–D9，每项均带推荐值）。其中 3 个影响最大，先列于此：

- **D1**：领域数据用「单张 `records` 表」还是「每领域一张表」
- **D2**：采集包写入的原子性——整包回滚，还是逐条跳过
- **D6**：`kind` 命名空间是开放还是白名单

---

## 1. 事实基线（可复现）

本节所有结论均可用附录 B 的命令复现。

### 1.1 测试现状：13 个用例，4 红

```
$ python3 -m pytest -q
4 failed, 9 passed in 5.75s
```

| 失败用例 | 直接原因 |
|---|---|
| `test_sse_stream_and_export_oss` | 子进程 `python -m loomind` → `No module named 'loomind'` |
| `test_stdio_mcp_subprocess_7_tools` | 同上 |
| `test_modern_web_design_and_security_headers` | 读 `ROOT/"loomind"/static/workbench.css`，目录已改名 |
| `test_oss_privacy_audit` | `README.md:150` 含禁用词 `ccusage` |

**4 个里有 3 个同源：`loomind` → `loomind_bench` 的重命名只完成了一部分。** HEAD 提交 `17f954e` 修好了 `skills/` 文档，但代码、打包配置、测试尚未同步。

### 1.2 S1-1：`export-oss` 静默产出空包（最严重）

`loomind_bench/cli.py:117`：

```python
for folder in ("loomind", "plugins", "skills", "examples", "tests"):
    src = src_root / folder
    if src.exists():              # ← 目录已不存在，静默跳过
        shutil.copytree(...)
```

仓库里已无 `loomind/` 目录，`exists()` 为 False，**被静默跳过**。实测：

```
$ python3 -m loomind_bench export-oss --out /tmp/oss-check --force
Exported clean open-source tree to /tmp/oss-check
exit=0                                    ← 成功退出

$ find /tmp/oss-check -maxdepth 1 | sort
/tmp/oss-check/.gitignore
/tmp/oss-check/examples
/tmp/oss-check/plugins                    ← 只有插件，没有核心包
/tmp/oss-check/pyproject.toml
/tmp/oss-check/skills
/tmp/oss-check/tests

$ find /tmp/oss-check -name "*.py" | wc -l
6                                         ← 全部来自 plugins/，核心 0 个
```

补充：`README_OSS.md` 不存在，而 `cli.py:127` 只在它存在时才拷贝 README，所以产物连 README 都没有。

**为什么定为 S1**：这是 README 和 dev-spec 都写明的「可随时验证开源干净度」的发布通道。它当前的行为是**成功退出 + 打印成功信息 + 产出不可用的包**，比直接报错危险得多——最坏情况是有人照此发布一个空仓库。

### 1.3 S1-2：打包配置指向不存在的模块

| 位置 | 内容 | 后果 |
|---|---|---|
| `pyproject.toml:28` | `loomind = "loomind.cli:main"` | `pip install` 后 `loomind` 命令不存在 |
| `pyproject.toml:35` | `[tool.setuptools.package-data] loomind = ["templates/...", "static/*"]` | 键名不是包名 → **非 editable 安装不含模板与静态资源** → 首次访问页面即 `TemplateNotFound` |

第 2 条尤其隐蔽：editable 安装（`-e .`，README 快速开始的写法）读的是源码目录，一切正常；只有真正 `pip install` 到别处才会炸。也就是说**这个 bug 不会在开发期暴露，只在分发时暴露**。

### 1.4 S2：测试引用旧包名

`tests/test_loomind.py` 中 6 处硬编码：

| 行 | 内容 |
|---|---|
| 434, 459 | `[sys.executable, "-m", "loomind", ...]` |
| 441 | `assert (oss_dir / "loomind" / "server.py").exists()` |
| 772, 776 | `ROOT / "loomind" / "static" / ...` |
| 822 | `targets = ["loomind", ...]` |

注：`test:90` 的 `assert client.get("/finance").status_code == 404` 是**有意为之的能力边界断言**，不是错误——但任何把财务提升为核心页面的改动都必须同步修改它。

### 1.5 S4：文档与代码漂移

| 事实（代码） | 文档声称 |
|---|---|
| `validator.py:42` `doing` ≤ **140** 字 | `README.md:176`：≤ **35** 字 |
| `validator.py:50` `next` ≤ **120** 字 | `README.md:176`：≤ **3 步** |
| `mcp_server.py` 注册 **3** 个 resource（now / connections / llms.txt） | `README.md:47`：2 个；`skills/.../SKILL.md:32`：2 个 |
| `mcp_server.py` **8** 个 tool | README 与 SKILL 均为 8 ✅（已同步） |

对一个「人看 README、agent 读 SKILL」的项目，文档漂移的代价高于普通项目：**agent 会照着错的手册写出错的代码**。字数上限尤其严重——按 35 字设计的入库内容，会在 140 字的实际校验下显得过度精简。

### 1.6 S4：WebMCP 为死代码

`static/app.js:380` 与 `:511` 使用 `navigator.modelContext`；按当前 W3C 草案应为 `document.modelContext`。后果：注册**静默失效，无任何报错**，浏览器 agent 通道实际不可用。建议二选一：改两行，或删除并同步 README 的「实验性」表述。

---

## 2. 架构评审

### 2.1 资产（应当保护、不得绕过的部分）

| 资产 | 位置 | 为什么重要 |
|---|---|---|
| 租约式认领 | `db.py:claim()` | 单个 `BEGIN IMMEDIATE` 内完成：清过期 → 存在性 → 子项目拒领 → 暂停态 → `agent_claimable` → **阻塞决策拦截** → 占用判定/幂等续租。多 agent 协作的正确性建立在此之上 |
| 单一数据库、四个出口 | MCP 工具 / `/api/v1` / SSE / SSR 页面 | 「人和 agent 读同一份事实」由结构保证，而非约定 |
| 采集协议 | `plugins/PROTOCOL.md` + `ingest_plugin()` | 外部数据不进核心代码；`plugin_reports` 的 `UNIQUE(plugin_id, report_id)` 提供**包级幂等** |
| 风格校验 | `validator.py` | 拒收聊天转述词，强制工程短语；这是「存结论不存对话」的执行机制 |

### 2.2 债务清单

#### D-Debt-1：采集层只存快照，不存历史 —— 严重度 S3（阻塞扩展）

```python
# db.py:979
ON CONFLICT(plugin_id) DO UPDATE SET payload_json = excluded.payload_json
```

- `plugin_data`：每个插件只剩**最后一包**，整包覆盖。
- `plugin_reports`：有历史，但只存 `status / error / source_results`，**不存 payload**。

**结论：当前数据库里不存在任何时间序列存储。** 用量页能显示「今日/近 7 天」，是因为插件每次上报时自己把 7 天明细算好塞进 payload——历史回溯的责任被推给了插件。财务流水、余额曲线、用量趋势这类需要逐日沉淀的数据，用这个模型存不住。

#### D-Debt-2：领域写入是硬编码特例 —— 严重度 S3（正是本次设计的起点）

```python
# db.py:989
if status in ("ok","partial") and payload.get("kind") == "ideas" and isinstance(payload.get("items"), list):
    for it in payload["items"]:
        conn.execute("INSERT INTO ideas ... ON CONFLICT(slug) DO UPDATE ...")
```

这已经是「payload 声明 `kind` → 同事务写入领域表」的完整模式，且位置正确（与快照写入同处一个事务）。它的唯一问题是**用 `if` 实现而非注册表**，导致：每新增一个领域都要改核心 `db.py`，接口退化为「核心知道所有领域」。

#### D-Debt-3：没有数据库迁移机制 —— 严重度 S3

全仓库检索 `PRAGMA user_version` / `ALTER TABLE` / `migrat`：**零命中**。`init_schema()` 全部为 `CREATE TABLE IF NOT EXISTS`。

| 变更类型 | 老实例（已有 db 文件） | 新实例 |
|---|---|---|
| 新增表 | ✅ 会创建 | ✅ 会创建 |
| 给已有表**加列** | ❌ **静默不生效**，读取时返回 KeyError / None | ✅ |
| 修改列约束/类型 | ❌ 静默不生效 | ✅ |

**这条直接约束了第 3 节的设计：领域表只许新增，不许改列。** 若需要版本化，见 §4.2。

#### D-Debt-4：文档漂移 —— 严重度 S4，见 §1.5

#### D-Debt-5：WebMCP 死代码 —— 严重度 S4，见 §1.6

### 2.3 债务优先级

| 级别 | 项 | 理由 |
|---|---|---|
| **S1** | `export-oss` 空包、`pyproject` 入口点与 package-data | 阻塞发布；其中一项为「静默成功」 |
| **S2** | 测试 4 红 | 阻塞开发：红灯期间任何重构都无法验证 |
| **S3** | 无历史存储、领域写入硬编码、无迁移 | 阻塞本次扩展目标 |
| **S4** | 文档漂移、WebMCP | 卫生问题，可并行处理 |

---

## 3. 设计：通用数据源接入

### 3.1 目标与非目标

**目标**

- G1 新增一个数据领域（财务、课程、用量……）**不改 `loomind_bench/` 下任何文件**。
- G2 领域数据可查询、可聚合、可随时间累积（补 D-Debt-1）。
- G3 保持现有采集协议不变：`POST /api/v1/ingest/{plugin_id}`、`status`、`data_at`、`report_id`、`source_results` 语义全部保留。
- G4 未知领域**不影响**现有行为（降级为只存快照）。

**非目标**

- N1 不做跨领域的通用查询 DSL（如「所有领域按 project_slug 聚合」）——先用领域自己的 adapter 出视图模型。
- N2 不做实时流式写入（批量上报足够）。
- N3 不引入外部数据库或消息队列。

### 3.2 三层职责模型

```
        插件（进程外）                       核心（进程内）
   ┌──────────────────┐        ┌──────────────────────────────────┐
   │ collector.py     │  POST  │ ingest_plugin()                  │
   │  读 CSV / 账单    │ ─────► │  BEGIN IMMEDIATE                 │
   │  组装 payload     │        │   ├─ plugin_reports  包级幂等     │
   └──────────────────┘        │   ├─ plugin_data     快照（原样）  │
                               │   ├─ ADAPTERS[kind]  领域落地 ◄── 新增
                               │   └─ events          变更事件      │
                               │  COMMIT → _publish("ingest")      │
                               └──────────────────────────────────┘
```

三张表各司其职，**不合并**：

| 表 | 语义 | 生命周期 | 是否可查 |
|---|---|---|---|
| `plugin_data` | **最近一次全量快照**（原样保留，供仪表盘直读） | 覆盖 | 是（按 plugin_id） |
| `records` | **领域事实**（结构化，可查询/聚合/累积） | 累积 upsert | 是（按 kind/时间） |
| `plugin_reports` | **上报元数据**（健康度、幂等键） | 累积 | 是（按 plugin_id） |

### 3.3 表结构

```sql
-- 新增：领域事实落地表
CREATE TABLE IF NOT EXISTS records (
    kind         TEXT NOT NULL,   -- 'finance.flow' / 'usage.day'
    entity_id    TEXT NOT NULL,   -- 领域内唯一键，插件提供
    ts           TEXT NOT NULL,   -- 业务时间（ISO8601），非写入时间
    payload_json TEXT NOT NULL,   -- 该条目的完整数据
    plugin_id    TEXT NOT NULL,   -- 数据来源，便于溯源与清理
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (kind, entity_id)
);
CREATE INDEX IF NOT EXISTS idx_records_kind_ts ON records(kind, ts DESC);
CREATE INDEX IF NOT EXISTS idx_records_plugin  ON records(plugin_id);
```

**为什么用单表而不是每领域一张表**：`init_schema()` 无迁移机制（D-Debt-3），每新增领域都要改核心 schema，直接违反 G1。单表 + `kind` 分区让新增领域**零 schema 变更**。

**`entity_id` 约定**（需写入 PROTOCOL.md）

1. 在所属 `kind` 内唯一，由插件负责；
2. **同一业务对象被修正时复用同一 `entity_id`** → 触发 upsert，不产生重复行；
3. 复合语义自行拼接，如「某来源某天的用量」→ `entity_id = "claude:2025-12-01"`；
4. 格式建议 `[a-zA-Z0-9._:-]{1,200}`，核心侧校验。

### 3.4 Adapter 协议与注册表

```python
# loomind_bench/adapters/base.py（新增）
class DomainAdapter(Protocol):
    kind: str                          # 'finance.flow'
    schema: type[BaseModel]            # 单条目校验模型（pydantic v2）

    def apply(self, conn: sqlite3.Connection, items: list[dict], ctx: ApplyContext) -> int:
        """在调用方已开启的事务内执行，禁止自行 COMMIT。返回写入条数。"""
```

```python
# loomind_bench/adapters/__init__.py（新增）
ADAPTERS: dict[str, DomainAdapter] = {
    "ideas": IdeasAdapter(),        # 由 db.py:989 的特例迁入，行为保持不变
}
```

**核心改造点**（`db.py:989` 一带）：

```python
- if status in ("ok","partial") and payload.get("kind") == "ideas" and ...:
-     for it in payload["items"]:
-         conn.execute("INSERT INTO ideas ...")
+ if status in ("ok", "partial"):
+     kind = payload.get("kind")
+     adapter = ADAPTERS.get(kind)
+     if adapter:
+         items = payload.get("items") or []
+         adapter.apply(conn, items, ApplyContext(plugin_id=pid, data_at=data_at, ts=ts))
```

`ideas` 的行为必须**逐字段保持等价**（含 `ON CONFLICT(slug) DO UPDATE` 里的 `CASE WHEN` 逻辑），以保证现有测试不变红——这是本重构的验收条件。

### 3.5 插件侧 payload 契约

在 `plugins/PROTOCOL.md` 新增一节，**不修改 `IngestRequest` 结构**：

```jsonc
{
  "schema_version": "1.0",
  "report_id": "2025-12-01-run",
  "status": "ok",
  "data_at": "2025-12-01T23:59:59+08:00",
  "payload": {
    "kind": "finance.flow",
    "items": [
      { "entity_id": "alipay:20251201:0001", "ts": "2025-12-01", "amount_cents": -12800, "category": "餐饮", "project_slug": "" }
    ]
  }
}
```

兼容性关键点：`kind` 与 `items` 放在 `payload` 内部，而 `payload` 在 `schemas.py:IngestRequest` 中是 `Dict[str, Any]`。因此**无需提升 `schema_version`，也无需改动 `extra="forbid"` 的顶层字段集**，老插件与老代码均不受影响。

### 3.6 写入语义（需评审确认）

| 语义 | 建议 | 理由 |
|---|---|---|
| 原子性 | **整包回滚**：任一条目校验失败 → 整个事务 ROLLBACK，返回 422 与逐条错误 | 财务场景下「写进去一半」比「全没写」危险；也符合现有 `BEGIN IMMEDIATE` 的使用习惯 |
| 幂等 | 包级：`plugin_reports(plugin_id, report_id)` 已有；条目级：`PRIMARY KEY(kind, entity_id)` | 插件重发同一包、或重发同一批流水，均不产生重复 |
| 时间语义 | `ts` = 业务时间（流水日期、统计日）；`updated_at` = 写入时间 | 历史补录时二者不同，必须分开 |
| 陈旧数据 | `ts` 早于库内同 `entity_id` 的 `ts` 时**仍接受**（补录合法），但不回退 `data_at` | 采集器补历史是常见需求 |
| 未知 kind | 只写快照，不报错，`events` 记一条 `ingest_unknown_kind` | 保证 G4；同时让「插件写了但没人接」可被发现 |
| 规模上限 | 单包 `items` ≤ 5000；`payload` 序列化后 ≤ 4 MiB，超限 413 | 防止单事务过长阻塞认领路径（同一 SQLite 文件） |

### 3.7 读取与展示

**通用读接口（核心）**

```python
def list_records(self, kind: str, since: str = "", until: str = "",
                 plugin_id: str = "", limit: int = 1000) -> list[dict]
def sum_records(self, kind: str, field: str, group_by: str = "") -> dict[str, float]
```

初期聚合在 Python 侧完成，不依赖 SQLite JSON1（可移植性优先；个人工作台量级 <10 万条足够）。

**展示层——两个选项**

| 选项 | 做法 | 适用 |
|---|---|---|
| A 实例私有页（推荐先做） | `instance/site.json` 的 `custom_pages` + `instance/pages/*.html`，核心 **0 行改动** | 个人使用、形态未定 |
| B 核心页面 | `config.py:DEFAULT_MODULES` + `web_render.py:NAV_SPEC` + 模板 + `server.py` 路由 | 成熟后提升为公共能力 |

选项 A 依赖 `config.py:31` 已有的 `CustomPageConfig`与 `server.py:461` 的 `_register_custom_page`，数据从 `site_kv` 或 `records` 读。

**MCP 侧**：只加**只读**工具，不给写工具。

```python
@mcp.tool()
def loomind_money(period: str = "month", slug: str = "") -> dict: ...
# 返回：预算 / 已花 / 结余 / 是否超支 / data_at 新鲜度
```

理由：这个面板的写入语义是「记录结论」，而财务流水属于外部事实，应由采集器写入；给 agent 开写钱的口子收益低、风险高。

### 3.8 财务作为首个 adopter（端到端验证）

```
plugins/finance-tracker/collector.py    解析 CSV/账单导出 → payload(kind="finance.flow")
        │ POST /api/v1/ingest/finance-tracker
        ▼
adapters/finance.py                     FinanceFlowAdapter.apply() → records(kind="finance.flow")
        ├─ budgets 单独 kind："finance.budget"
        ▼
instance/pages/finance.html             读 records 渲染（选项 A）
        ▼
MCP loomind_money()                     给 agent 的只读视图
```

约束：

1. **金额一律整数分**（`amount_cents`）。`db.py` 无 Decimal 支持，浮点记钱必然对不平。
2. **`project_slug` 必须走 `resolve_project_slug()`**（`db.py:288`），复用 `project_aliases`，否则财务与项目两套名称会立刻分叉。
3. 财务**不新建项目体系**，只做归因（这笔钱属于哪个 slug）。

---

## 4. 迁移与兼容

### 4.1 无迁移机制下的应对（当前状态）

- 领域数据只进 `records`（新表）→ 老实例首次启动即自动建表，安全。
- **禁止**给 `projects` / `ideas` / `events` 等既有表加列。
- 若将来确需加列，必须同时引入 §4.2。

### 4.2 引入 `user_version` 的最小方案（建议本次一并做）

```python
SCHEMA_VERSION = 2

def init_schema(self):
    with self._connect() as conn:
        cur = conn.execute("PRAGMA user_version").fetchone()[0]
        conn.executescript(SCHEMA_V1_SQL)          # 全 IF NOT EXISTS，天然幂等
        if cur < 2:
            conn.executescript(SCHEMA_V2_SQL)      # records 表 + 索引
            conn.execute("PRAGMA user_version = 2")
```

成本极低（现在只有一个实例），收益是**从「永远不能改列」变为「可以安全演进」**。若现在不做，等有第二个实例时再补，成本会高一个量级。

### 4.3 破坏性变更清单

| 变更 | 影响 | 处置 |
|---|---|---|
| `db.py:989` 特例迁入 adapter | 无外部行为变化 | 以现有测试全绿为验收 |
| 新增 `records` 表 | 无 | `IF NOT EXISTS` |
| `pyproject` 入口点/package-data 更正 | 修正，非破坏 | 需验证非 editable 安装 |
| `export-oss` 修正 | 产物首次真正包含核心包 | **需重新检查泄漏**（此前从未真正导出过核心包，等于从未验证） |
| `tests:90` 若财务提升为核心页面 | 断言需改 | 走选项 A 则不受影响 |

> 注意：`export-oss` 修好之后，产物的内容会**第一次**接受 `test_oss_privacy_audit` 的真实检验。此前该测试之所以「跑过」了部分断言，是因为产物里根本没有核心代码。修复该项时必须重跑全量隐私审计。

---

## 5. 实施计划

| 阶段 | 内容 | 验收标准 |
|---|---|---|
| **P0** | 修 `export-oss` 目录名、`pyproject.toml:28/35`、`tests` 6 处硬编码、`README.md:150` 禁用词 | `pytest -q` → **13 passed**；`export-oss` 产物含 `loomind_bench/` 且 `python -c "import loomind_bench"` 可运行；非 editable 安装后页面可渲染 |
| **P0** | 文档对齐：`README:47`（3 resources）、`README:176`（字数上限 140/120）、`SKILL.md:32` | 文档数值与 `validator.py` 一致 |
| **P1** | 抽 `ADAPTERS` 注册表，`ideas` 迁入为首个 adapter | 行为等价；13 passed |
| **P1** | `records` 表 + `user_version` 迁移 + `list_records/sum_records` | 新增表自动出现于老库；有覆盖测试 |
| **P1** | 新增内置 `usage.day` adapter（用已有领域验证抽象） | 用量页数据可由 `records` 复算，与现快照一致 |
| **P2** | `finance-tracker` 插件 + `instance/pages/finance.html` + `loomind_money` 工具 | 端到端：CSV → 入库 → 页面 → MCP 查询 |
| **P2** | WebMCP：改 `document.modelContext` 或删除 | 二选一，不留静默失效 |
| **P3** | `records` 保留策略、清理命令、导出/备份 | 可选 |

依赖关系：P0 → P1 → P2，串行。P0 的两条可并行。

---

## 6. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| `records` 单表随时间膨胀 | 查询变慢 | 索引 + 保留策略；量级 <10 万条时无感 |
| adapter 注册表成为新的「核心必须知道所有领域」 | 抽象失效 | adapter 放独立模块，核心只 `from .adapters import ADAPTERS` |
| 整包回滚导致一条脏数据阻塞整包 | 采集频繁失败 | 422 返回逐条错误，插件侧丢弃坏条目重发；`plugin_reports` 记录失败原因 |
| 财务数据敏感 | 泄漏 | `instance/` 已 gitignore；`export-oss` 不导出 `instance/`；MCP 只读且需 Bearer |
| 修好 `export-oss` 后首次真实审计可能暴露新泄漏 | 发布受阻 | 视为预期结果，提前安排处理时间 |
| `kind` 若不做白名单 | 任意写表风险 | 见 D6，建议白名单注册 |

---

## 7. 评审决策点

> 每项已给推荐值，若无异议可直接按推荐执行。

| # | 决策 | 选项 | 推荐 | 理由 |
|---|---|---|---|---|
| **D1** | 领域数据表形态 | A 单张 `records` 表 / B 每领域一张表 | **A** | 无迁移机制下 B 会迫使每次加领域都改核心 schema，违反 G1 |
| **D2** | 采集包原子性 | A 整包回滚 / B 逐条跳过并标 partial | **A** | 财务场景「写一半」比「全没写」更难排查 |
| **D3** | 财务金额单位 | A 整数分 / B 浮点元 / C 字符串 | **A** | 无 Decimal 支持，B 必然对不平 |
| **D4** | `records` 保留策略 | A 永久 + 手动清理 / B 自动滚动窗口 | **A（先）** | 个人工作台无压力；自动删除风险高于收益 |
| **D5** | 是否现在引入 `user_version` 迁移 | A 是 / B 否 | **A** | 单实例期成本最低；拖延成本非线性增长 |
| **D6** | `kind` 命名空间 | A 白名单注册 / B 允许任意 kind | **A** | B 等于开放任意 payload 写入，且无 adapter 就无 schema 校验 |
| **D7** | 财务页面 | A `instance/pages` 私有页 / B 核心页面 | **A（先）** | 核心 0 改动；形态稳定后再提升 |
| **D8** | `loomind_money` 是否给写工具 | A 只读 / B 读+写 | **A** | 写语义应由采集器承担；agent 直接改钱风险高 |
| **D9** | WebMCP | A 修 `document.modelContext` / B 删除 | **A** | 两行成本，且是 README 宣称的能力 |

---

## 附录 A：变更点索引（基线 `17f954e`）

| 文件:行 | 现状 | 目标 |
|---|---|---|
| `loomind_bench/cli.py:117` | `for folder in ("loomind", ...)` | `("loomind_bench", "plugins", "skills", "examples", "tests")` + 缺失即 **失败退出** |
| `loomind_bench/cli.py:127` | 依赖不存在的 `README_OSS.md` | 明确回退到 `README.md` 或失败 |
| `pyproject.toml:28` | `loomind = "loomind.cli:main"` | `loomind = "loomind_bench.cli:main"` |
| `pyproject.toml:35` | `loomind = [...]` | `loomind_bench = [...]` |
| `tests/test_loomind.py:434,441,459,772,776,822` | `loomind` | `loomind_bench` |
| `README.md:150` | 含 `ccusage` | 改为中性描述（如「AI 工具用量统计」） |
| `README.md:47` | 「2 个 resource」 | 「3 个」 |
| `README.md:176` | 35 字 / 3 步 | 140 字 / 120 字 |
| `db.py:989` | `if kind == "ideas"` | `ADAPTERS.get(kind)` |
| `db.py:1102-1140` | 读辅助方法区，无 `records` 读写 | 增 `list_records` / `sum_records` |
| `db.py:121` `init_schema` | 无版本 | `PRAGMA user_version` |
| `static/app.js:380,511` | `navigator.modelContext` | `document.modelContext` |

## 附录 B：复现命令

```bash
cd /mnt/d/IC_program/Projects/Loomind-Bench

# 1. 测试基线（应为 4 failed, 9 passed）
python3 -m pytest -q

# 2. export-oss 空包复现
python3 -m loomind_bench export-oss --out /tmp/oss-check --force
find /tmp/oss-check -name "*.py" | wc -l        # 6（全部来自 plugins/）

# 3. 旧包名残留
grep -rn '"loomind"\|loomind\.cli\|-m loomind"' --include=*.py --include=*.toml .

# 4. 字数上限真实值
sed -n '40,55p' loomind_bench/validator.py

# 5. 迁移机制缺失确认（应无输出）
grep -rn "user_version\|ALTER TABLE" loomind_bench/

# 6. 隐私审计禁用词位置
sed -n '150p' README.md
```

## 附录 C：术语

| 术语 | 含义 |
|---|---|
| kind | 领域标识，形如 `domain.entity`，如 `finance.flow` |
| entity_id | 领域内业务主键，由插件提供，用于 upsert 去重 |
| adapter | 把某个 kind 的条目写入领域表并做 schema 校验的组件 |
| 快照 | `plugin_data` 中插件最近一次上报的完整 payload（原样保存） |
| 租约 | `claims` 中的认领有效期，默认 30 分钟，过期自动释放 |
| report_id | 单次上报的幂等键，防重放 |
