# Loomind-Bench

Loomind-Bench 是面向人机协作的信息组织与交互平台。它可以独立运行，也可以作为 Loomind（织心）陪伴型 Agent 的系统插件。

用户可以用自然语言描述工作台，外部 Agent 通过 Builder 预览、发布和增量修改应用。已发布的应用可独立运行。R3 已接入数据集、用量和 Git 指标，支持跨来源组合与总览卡片管理。详见[文档目录](docs/)、[总览实例协议](docs/r3-d1-overview-instances.md)和 [R3 验收记录](docs/r3-e1-acceptance.md)。

用户决定用途和授权。日常勾选、保存、查询与刷新由程序完成。R4 支持用户巡查、标记和备注项目条目，外部 Agent 可按项目规则读取反馈。产品卡片与研究表格已完成双项目隔离验证。详见 [R4 架构](docs/architecture-2026-12-09/README.md#r4)。

## 先试用

在源码根目录使用 Python 3.11 或更新版本，选择一个全新的演示目录。以下命令适用于 Linux、macOS 和 WSL。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/loomind init --demo --out instance/try
.venv/bin/loomind serve --config instance/try/site.json --host 127.0.0.1 --port 8130
```

打开 [本地工作台](http://127.0.0.1:8130/)，查看示例项目。演示配置默认关闭鉴权，只用于本机样本。个人资料使用独立实例，先按[安装指南](install.md)配置凭据。

## 选择最简单的做法

| 目标 | 从这里开始 |
|---|---|
| 临时查询、记录想法、维护项目 | 用已有记录和[数据操作指导](skills/loomind-content-ops/SKILL.md) |
| 经常看一个指标 | 在已有页面增加标准组件，先核对数据来源 |
| 搭建自己的工作页 | [页面搭建](skills/loomind-page/SKILL.md)与[现行接口](docs/page-system.md) |
| 连接独立工程 | [采集器说明](plugins/README.md)与[采集协议](plugins/PROTOCOL.md) |
| 接入 Agent | [安装与 MCP](skills/loomind-setup/SKILL.md)，按需发现能力 |
| 了解产品方向 | [统一架构与迁移验收](docs/architecture-2026-12-09/README.md) |

## 当前边界

当前可用 FastAPI、SQLite、React 页面编辑器、MCP、HTTP、Python SDK 和外部采集器。无需模型即可使用基础功能。[语义检索](docs/semantic-discovery.md)为可选模块。旧版 HTML 模板渲染已整体移除，React SPA 为唯一界面运行时。

新增页面统一使用 React，优先组合现有组件，必要时补局部 TSX。插件独立安装、完整跨插件卡片目录、Core 与 Model 可卸载、统一确认机制属于迁移目标。运行时能力以当前实例发现结果为准。

**Bench 承载能力，插件提供能力，Agent 使用能力，人决定能力的用途。**

[MIT 许可](LICENSE)
