# Loomind-Bench

**独立运行的人机协作工作台：查看项目与思想成果，读写业务记录，使用页面与工具。**

Loomind-Bench 同时是织心 Loomind 的附属能力模块；智能与长期记忆主要由织心负责。新能力以[统一架构稿](docs/architecture-2026-12-09/README.md)为准，R1 通用记录闭环和 R2 可选向量检索仍按阶段交付。

[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![MCP](https://img.shields.io/badge/MCP-2.0%20%7C%201.x%20兼容-6E56CF)](https://modelcontextprotocol.io/)
[![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![WebMCP](https://img.shields.io/badge/WebMCP-实验性-orange)](https://webmachinelearning.github.io/webmcp/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

---

## 解决什么问题

几个 agent 加一个人同时推进多个项目时，三件事必然坏掉：

| 问题                  | 没有它               | 有它                                                    |
| --------------------- | -------------------- | ------------------------------------------------------- |
| 两个 agent 领同一件事 | 重复劳动，或互相覆盖 | 原子认领 + 30 分钟租约，过期自动释放                    |
| 项目状态散在对话里    | 每次都要重新翻一遍   | 一个 `loomind_status` 拿到焦点 / 可领取 / 已领取 / 阻塞 |
| 干完了没人知道        | 靠人转发             | 写入进展就产生一条时间线事件                            |
| 想法沉底              | 找不回来             | 结构化入库，带类型和阶段                                |
| 待拍板的事一直悬着    | 反复讨论             | 挂成明确的问题，带选项和依据                            |

它存**结论**，不存对话：项目到哪一步、下一步是什么、什么在等人决定。

---

## 当前能力

### 一、MCP 接入

| 工具                  | 作用                                                 |
| --------------------- | ---------------------------------------------------- |
| `loomind_status`      | 焦点项目 + 可领取 + 已领取（谁、多久）+ 阻塞项       |
| `loomind_claim`       | 原子领取（带租约）                                   |
| `loomind_release`     | 归还                                                 |
| `loomind_progress`    | 写进展 → 更新 `doing` + 追加时间线事件               |
| `loomind_timeline`    | 某个项目最近 N 天发生了什么                          |
| `loomind_idea`        | 记想法，正文 / 类型 / 阶段一次写完                   |
| `loomind_decision`    | 挂待拍板事项，带选项与依据                           |
| `loomind_connections` | 查采集来源的健康状态：最近成功、连续失败、数据新鲜度 |

优先使用 `loomind_data` 发现和操作已授权资源，按需读取精简的 `loomind://context`；上表为兼容项目工具。简单创建不强制先读全量上下文或认领项目。实际工具及资源以服务发现为准。

传输支持 **Streamable HTTP**（`/mcp`）和 **stdio**（`python -m loomind_bench mcp`）。

### 二、采集协议（collector protocol）

外部数据源通过统一协议接入，不写死进核心：

- **注册**：来源在 `plugins/*/config.json` 声明范围与服务对象
- **上报**：`POST /api/v1/ingest/{plugin_id}`，带 `status` / `error` / `payload`
- **健康判定**：连续失败计数、最近成功时间、数据新鲜度；异常在「数据连接」页可见
- **查询**：页面、`/api/v1/status`、MCP `loomind_connections` 三处同一份状态
- **重试**：失败按退避重试，不静默吞错

完整字段、错误码与迁移说明见 [`plugins/PROTOCOL.md`](plugins/PROTOCOL.md)。

### 三、Web 工作台

React 页面通过统一宿主展示。普通查看不创建编辑草稿，进入编辑后按需加载维护能力；已有页面、数据、布局与主题保持兼容。发行包包含构建产物，修改前端源码需在 `web/` 安装依赖并运行构建。

- SSE 实时推送（`/api/v1/stream`），页面自动刷新
- 深色 / 浅色 / 跟随系统，对比度按 WCAG 校验
- 键盘导航、跳至主内容、非阻塞提示
- 浏览器用户会话、独立 Agent 凭据及资源范围；旧读写 token 保留工作区兼容访问

### 四、HTTP API

```
读：  GET  /api/v1/status   /api/v1/timeline   /api/v1/stream
写：  POST /api/v1/claim    /release  /progress  /ideas  /decisions
统一资源： GET/POST /api/v1/data/...；GET /api/v1/context
机器入口：  /now.json   /llms.txt   /llms-full.txt
插件上报：  POST /api/v1/ingest/{plugin_id}
```

### 实验与未交付范围

WebMCP 等实验接口不作为基础业务或发布前置；自动整理、应用构建新协议及向量组件的目标与状态见统一架构稿。长期记忆、人格认知和历史对话管理由织心承担。

---

## 快速开始

需要展示原版个人工作台时，可用 Dashboard 演示启动完整页面并通过 MCP 写入。参见 [Dashboard 演示](docs/dashboard-demo.md)。

可选的向量检索以及带来源版本的关联提案见[语义发现与关联审阅](docs/semantic-discovery.md)。

### 让人装

```bash
./install.sh --demo     # 建 venv、装包、初始化、跑体检
.venv/bin/python -m loomind_bench serve --port 8130
```

完整步骤见 [install.md](install.md)：认证、systemd 服务、采集器、故障排查。

### 让 AI 装

向 Agent 提供 [install.md](install.md)，指定实例目录及授权范围。以健康检查、实际 MCP 能力发现、授权读写回执及页面访问验证安装结果，不要求固定工具数量或每条记录都先认领项目。

### 手动装

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"

# 生成演示实例（4 项目 / 2 决策 / 2 想法）
.venv/bin/python -m loomind_bench init --demo

# 健康检查
.venv/bin/python -m loomind_bench doctor

# 起服务（Web + MCP）
.venv/bin/python -m loomind_bench serve --port 8123
```

不用 uv 也行：

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
python -m loomind_bench init --demo
python -m loomind_bench serve --port 8123
```

### 命令行

```bash
python -m loomind_bench init --demo      # 初始化实例 + 演示数据
python -m loomind_bench seed --file X    # 从 JSON 种子导入
python -m loomind_bench serve            # FastAPI + MCP（HTTP）
python -m loomind_bench mcp              # MCP over stdio
python -m loomind_bench doctor           # 配置与数据库体检
python -m loomind_bench export-oss       # 导出干净的可发布树
```

---

## 结构

```text
loomind_bench/
├── core/          SQLite、业务操作、资源授权、上下文、页面与组件校验
├── agent/         MCP 传输及兼容工具
├── web/           FastAPI、会话、HTTP 数据接口和通知
├── page_system/   页面资源、共享组件清单、主题与受控静态导出
├── webdist/       随包交付的前端构建产物
├── sdk.py         统一 Python 客户端
└── cli.py         初始化、体检、页面维护与源码导出
web/               React 前端源码，编辑器按需加载
plugins/           可选采集器与快照上报协议
skills/            按任务阅读的操作说明
```

**数据隔离**：所有可变的东西都在 `instance/`——`site.json`、SQLite 文件、页面配置与自定义样式，全部 gitignore。核心包不含任何用户路径、凭据或个人域名。

**基础部署**：FastAPI、MCP 与 SQLite；依赖以 `pyproject.toml` 为准。基础功能无需额外数据库或模型服务，Jinja 模板引擎已移除。

---

## 现有业务校验

项目工程进度保留对应业务校验；思想正文、决策依据等资料保留用户表达，避免把工程口吻规则套到原话。类型、长度、版本、授权与幂等检查继续执行。提交回执只证明平台写入，不能证明现实工作已完成。

---

## 当前状态

| 项       | 状态                                       |
| -------- | ------------------------------------------ |
| 本地可跑 | ✅ `init --demo` → `doctor` → `serve` 全通  |
| 存储     | ✅ SQLite WAL + 原子租约                    |
| MCP 2.0  | ✅ `/mcp` 需 Bearer；2.x 主用、1.x 回退保留 |
| 实验能力 | 不计入基础功能验收，状态以统一架构稿为准 |
| 包名     | ✅ 已统一为 `loomind_bench`                 |
| 许可证   | MIT                                        |

---

## 许可

MIT — 见 [LICENSE](LICENSE)。
