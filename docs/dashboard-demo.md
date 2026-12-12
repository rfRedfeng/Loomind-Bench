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

访问 <http://127.0.0.1:8136/>，使用新实例 `site.json` 中的 `auth.user_token` 登录。原文件保留在 Dashboard，项目等记录在新实例的 SQLite 中独立维护。财务、来信、课表和历史采集证据是导入快照。用量在收到 SDK 报告后可查看实时采集数据。含私人资料的实例用于本人查看，作品展示使用独立的演示实例。

## 采集器 SDK 和标准页面

在原版「用量」页点「打开 V2 标准用量页」。登录使用实例 `site.json` 中的 `auth.user_token`。`/usage` 复用 V2 的页面定义、输入绑定和布局配置。点击「编辑面板」可以调整组件布局，指标、热图、堆叠柱和来源表从同一份 SQLite 快照读取。已打开的标准页面收到上报事件后会自动刷新。

下面的采集器只产生虚构用量。使用演示实例的 `auth.write_token` 注册一次，之后只需 `auth.collector_tokens["usage-tracker"]` 上报。

```bash
read -rsp '工作区写令牌 ' LOOMIND_WRITE_TOKEN; echo
read -rsp '用量采集令牌 ' LOOMIND_COLLECTOR_TOKEN; echo
export LOOMIND_WRITE_TOKEN LOOMIND_COLLECTOR_TOKEN
python3 plugins/usage-tracker/demo.py --register --tokens 245000
unset LOOMIND_WRITE_TOKEN
python3 plugins/usage-tracker/demo.py --tokens 367000
unset LOOMIND_COLLECTOR_TOKEN
```

用 `--server http://127.0.0.1:8137` 指向其他本地端口。加 `--failed` 可演示采集失败，报告会出现在数据连接页，标准页继续显示最后一次可用数据并标明状态。真实用量可用同目录的 `collector.py` 配合授权的用量 JSON 或采集命令，配置示例见 `config.example.json`。由部署者选择运行时间。

安装 wheel 后，独立 SDK 和示例位于 Python 环境数据目录下的 `share/loomind-bench/collectors/`，可以一起复制到采集机器。早期 Dashboard 实例可在 `site.json` 中启用 `modules.usage`，并为 `auth.collector_tokens["usage-tracker"]` 配置独立令牌，重启后接入。

登录后，原版「用量」和「数据连接」也可读取 SDK 上报结果。访客打开合成演示时看到的是公开样例。授权 Agent 可以用 `loomind_data` 读取 `usage` 和 `connections`，或访问 `/llms.txt?resource=usage`。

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

## 在网页维护待办

打开「待办」并使用浏览器用户令牌登录。页面支持新增、修改标题和备注、标记完成及重新打开。总览展示待完成数、已完成数和最近记录。登录后的总览复用现有事件通道更新该区域。

网页和 MCP 的 `actions` 使用相同的 SQLite 记录。如果 Agent 先保存了同一条待办，浏览器会提示冲突，保留输入并显示当前标题及备注，用户对照后可以再次保存。写入无需在线模型或 Agent 宿主。
