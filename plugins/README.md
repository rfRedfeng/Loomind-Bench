# 连接外部工程

需要一次结果时直接读取已授权来源。持续采集才配置连接器。现有实现支持独立采集器通过 [Collector v1](PROTOCOL.md) 注册和上报。通用插件安装、卡片目录和跨插件调用见[设计稿](../docs/architecture-2026-12-09/README.md#c)，尚未完整实现。

## 优先复用已有来源

| 采集器 | 来源 | 核对项 |
|---|---|---|
| git-tracker | 本地或远程 Git 仓库 | 分支、提交时间、工作区状态、配置时区自然日今日提交数 |
| usage-tracker | 用量文件或已授权命令 | 统计周期、来源、更新时间 |
| optional/markdown-notes | Markdown 目录 | 仅核对采集内容，不承诺笔记双向写回 |
| optional/artifact-ci | 版本文件、CI 报告 | 区分最新有效结果和本次失败 |

复制需要的 config.example.json 到私有实例，按真实来源配置。保留 collector_sdk.py 与相对目录。先检查来源地址和命令，再执行示例。

```bash
python3 plugins/git-tracker/collector.py --config instance/git-tracker.json --dry-run
```

dry-run 跳过上报，仍可能读取文件、调用命令或访问远程来源。核对输出是否包含私人路径、日志或敏感内容。获得对应上报授权后去掉 --dry-run。

## 交付最小连接

1. 注册用工作空间写凭据。SDK 上报前执行注册。插件专属上报令牌由 auth.collector_tokens 与 report_token_env 配对，缺省回落到 token_env。限制执行环境，凭据不进入展示组件。
2. 复用 report_id 重试同一报告。GET /api/v1/connections、loomind_connections 和插件 reports 接口用于确认来源、状态与有效数据时间。
3. 在现有 React 页面验证一个真实字段。缺投影才补适配。检查来源过期、采集失败和单实例撤权。上报成功不表示已自动生成页面、长期记录或外部操作权限。
