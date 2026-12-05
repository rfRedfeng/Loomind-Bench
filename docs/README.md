# Loomind-Bench 文档

| 文件 | 范围 |
|---|---|
| [页面系统需求](requirements-page-system.md) | 数据通道、TSX、JSON 定义、固定网格与独立布局的设计目标 |
| [页面系统接口](page-system.md) | 当前文件格式、模块位置、API、SDK、检查与静态构建命令 |
| [业务信息系统需求](requirements-business-system.md) | Agent 整体上下文、业务维护时机和协作策略 |
| [AI 通道与数据链路审计（2026-12-05）](ai-channel-audit-2026-12-05.md) | 对照 AI 通道设计扫描接口、存储、上下文、权限及展示，附隔离复现证据 |

当前六个业务页使用统一 PageHost，后端注册表同时提供路由和导航；连接与设置保留管理页。业务数据、页面定义和用户布局分别维护。新页面采用目录式 page.json、data.json、layout.json，旧单文件 JSON / JSX 整页保留过渡兼容。

标准组件与自定义 TSX 组件通过同一接口获取数据、配置、刷新及受控写入能力。内置业务页适配现有业务表，自定义动态数据经 PageStore 校验 Schema 与 revision。布局保存使用文件锁、版本检查及原子替换。

文件工作空间无需数据库即可检查和静态构建；动态快照需显式选择页面。浏览器静态布局只保存在本地，支持导入预览和导出。公开前仍需确认所选业务数据的公开范围。

可运行示例位于 examples/page-system/，页面开发规范见 skills/loomind-page/SKILL.md。新增回归测试见 tests/test_page_system.py。

业务系统读取页面定义、Schema、业务数据及版本，不需要解析 TSX 或布局坐标，也不另建 AI 数据库。本次页面重构没有引入 Agent 调度或自动业务维护系统。
