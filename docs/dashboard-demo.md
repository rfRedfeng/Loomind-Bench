# Dashboard 演示

以 Dashboard 的页面、样式和交互为基础，接入 Loomind-Bench 的 SQLite、MCP 和机器可读索引。导入来源为 2026-12-12 的 Dashboard `be706fd`，包含总览、项目、财务、想法、日程、动态、来信、用量、数据连接及设置，以及项目详情和想法链接。

## 运行演示

在 Loomind-Bench 根目录执行，Python 需要 3.11 或更新版本。

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/loomind dashboard-init --out instance/dashboard-demo
.venv/bin/loomind serve --config instance/dashboard-demo/site.json --port 8135
```

打开 <http://127.0.0.1:8135/>。这个实例使用虚构项目、用量、财务和来信示例，浏览者可以直接访问页面和 `/llms.txt` 索引。完整上下文和写操作都需要凭据。每次初始化使用新的实例目录。

## 导入个人面板

将 `--source` 指向带有 `content/` 的 Dashboard checkout，选择一个新的输出目录。

```bash
.venv/bin/loomind dashboard-init \
  --source /home/redfeng/IC_program/Dashboard \
  --out instance/dashboard-private
.venv/bin/loomind serve --config instance/dashboard-private/site.json --port 8136
```

访问 <http://127.0.0.1:8136/>，使用新实例 `site.json` 中的 `auth.user_token` 登录。原文件保留在 Dashboard，项目等记录在新实例的 SQLite 中独立维护。财务、来信、课表、用量和历史采集证据是导入快照。含私人资料的实例用于本人查看，作品展示使用独立的演示实例。

## 在 MCP 客户端演示写入

连接 `http://127.0.0.1:8135/mcp`，选择 Streamable HTTP 并传入 `Authorization: Bearer <auth.write_token>`。令牌来自演示实例的 `site.json`，由演示者保管。只读客户端使用 `auth.read_token`。

调用 `loomind_data` 新建想法。

```json
{
  "resource_id": "ideas",
  "operation": "create",
  "request_id": "resume-demo-idea-001",
  "data": {
    "title": "为工程记录添加证据链接",
    "body": "让项目结论可以追溯到测试回执。"
  }
}
```

打开或刷新 `/ideas.html` 查看新记录，在 `/activity.html` 查看写入事件。用读取凭据访问 `/llms.txt` 可以看到索引及授权记录摘要，`/llms-full.txt?resource=ideas` 可读取详细内容。修改记录时使用读取返回的 `revision` 作为 `expected_revision`，并为新操作提供新的 `request_id`。相同请求重试复用原请求 ID，过期版本会被拒绝。

这个闭环使用现有业务资源，项目进展、想法、待办、待确认事项及日程的操作方式可用 `loomind_data` 的 `describe` 查询。
