# Loomind-Bench

**一张人和 AI agent 共用的工作台：认领任务、写进展、看谁在做什么。**

不存聊天记录，只存状态。人和 agent 读同一份事实。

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

## 四块能力

### 一、八个 MCP 工具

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

另有 2 个 MCP resource：`loomind://now`、`loomind://llms.txt`。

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

12 个服务端渲染页面，**零构建**——没有打包步骤，没有 `node_modules`。

- SSE 实时推送（`/api/v1/stream`），页面自动刷新
- 深色 / 浅色 / 跟随系统，对比度按 WCAG 校验
- 键盘导航、跳至主内容、非阻塞提示
- 读写双 token + cookie 会话

### 四、HTTP API

```
读：  GET  /api/v1/status   /api/v1/timeline   /api/v1/stream
写：  POST /api/v1/claim    /release  /progress  /ideas  /decisions
机器入口：  /now.json   /llms.txt
插件上报：  POST /api/v1/ingest/{plugin_id}
```

### 五、WebMCP（实验）

页面内用 `modelContext.registerTool` 把同样的动作暴露给**浏览器 agent**。命令行 agent 走 `/mcp`，浏览器 agent 走页面，后端是同一套 `/api/v1`。

> 按 W3C 草案，挂载点应是 `document.modelContext`；当前代码还写着旧的 `navigator.modelContext`，所以注册会静默失效，改两行即可。

---

## 快速开始

### 让人装

```bash
./install.sh --demo     # 建 venv、装包、初始化、跑体检
.venv/bin/python -m loomind_bench serve --port 8130
```

完整步骤见 [install.md](install.md)：认证、systemd 服务、采集器、故障排查。

### 让 AI 装

把 [agent_install.md](agent_install.md) 整份内容丢给任意 AI（Claude Code / Codex / Cursor /
WorkBuddy 都行），说一句「按这个装」。

它会自己 clone、建环境、初始化、启动，然后**逐项验证**（healthz 200 / 10 个 MCP
工具 / 页面能开），最后把 MCP 配置合并进对应客户端的配置文件。

里面写死了成功判据、失败对照表和边界（不覆盖已有数据、不用 sudo、不绑 0.0.0.0），
所以不会装到一半就说完成。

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

```
loomind_bench/            13 个模块，约 3500 行
├── db.py          1173   SQLite WAL，原子租约（BEGIN IMMEDIATE）
├── server.py       642   FastAPI 路由 + 模板渲染
├── web_render.py   447   页面组装
├── mcp_server.py   270   MCP 2.0（MCPServer）+ 1.x 回退
├── cli.py          191   init / seed / serve / mcp / doctor / export-oss
├── config.py       170   站点配置
├── seed.py         166   演示与种子导入
├── auth.py         156   token、cookie、CSRF、角色上下文
├── validator.py    124   入库文风校验
├── events.py        70   SSE 事件总线
├── schemas.py       53   Pydantic 请求体
└── templates/       12 个 Jinja2 模板
    static/          3 个文件

plugins/             独立采集器，不依赖核心
├── PROTOCOL.md         采集接入规范（注册 / 上报 / 健康 / 重试）
├── collector_sdk.py    采集器 SDK，统一上报与错误处理
├── git-tracker         仓库状态与提交
├── usage-tracker       ccusage 用量统计
└── optional/
    ├── artifact-ci     固件 / 构建产物
    └── markdown-notes  目录里的 md 笔记

skills/              给 agent 看的操作手册
├── loomind-content-ops   对话 → 入库（文风红线、字数上限）
├── loomind-dev-spec      改代码 / 排页面的架构契约
└── loomind-setup         安装、注册 MCP、配置定时任务
```

**数据隔离**：所有可变的东西都在 `instance/`——`site.json`、SQLite 文件、自定义模板与样式，全部 gitignore。核心包不含任何用户路径、凭据或个人域名。

**依赖很轻**：`fastapi`、`uvicorn`、`jinja2`、`mcp`。存储就一个 SQLite 文件，没有外部服务。

---

## 入库文风（写入时校验）

记录用**零人称、客观工作台口吻**。聊天转述词（"他说"、"他让我"）会被拒，必须转成工程短语。

| ❌                     | ✅                  |
| --------------------- | ------------------ |
| 他说数据层要先做      | 数据层优先         |
| 他让我把 OTA 改成分批 | OTA 分批下发待实现 |

字数上限：`doing` ≤ 35 字，`next` ≤ 3 步，`decision question` ≤ 25 字，`action` ≤ 25 字。不写完成百分比，提交不等于完成。

---

## 当前状态

| 项       | 状态                                       |
| -------- | ------------------------------------------ |
| 本地可跑 | ✅ `init --demo` → `doctor` → `serve` 全通  |
| 存储     | ✅ SQLite WAL + 原子租约                    |
| MCP 2.0  | ✅ `/mcp` 需 Bearer；2.x 主用、1.x 回退保留 |
| WebMCP   | ⚠️ 挂载点需改为 `document.modelContext`     |
| 包名     | ✅ 已统一为 `loomind_bench`                 |
| 许可证   | MIT                                        |

---

## 许可

MIT — 见 [LICENSE](LICENSE)。
