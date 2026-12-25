# 产品工作空间示例

这是 R4.1 首个应用的合成工作区示例，用来验证“项目发现 → 增量同步 → 人工标注 → 独立会话接续”的协作闭环。数据全部为合成内容，不包含真实实例、凭据或可重新生成产物。

## 文件

| 文件 | 用途 |
|---|---|
| `records.json` | 合成项目信息、`product_items` 与受限 `restricted_backlog` 的数据定义和记录 |
| `app-spec.json` | 可由 Builder 预览发布的巡查列表，原位切换表格并沿用搜索、筛选和排序 |
| `organization.json` | 项目规则：把 `inspection` 区域绑定到页面视图与 `dataset.product_items`，并声明匹配键与同步规则 |
| `README.md` | 用途、数据边界与验收入口说明 |

## 使用

确定性双会话回放（不调用模型，按公开 HTTP 入口执行）：

```bash
PYTHONPATH=. python examples/r4/dual_session.py --output examples/r4/dual-session-sample.json
```

真实浏览器验收（1280/390，Playwright + 临时隔离工作区）：

```bash
PYTHONPATH=. python examples/r4/verify_browser.py
```

脚本会在临时目录生成 `site.json` 与凭据；示例目录本身不保存凭据。`restricted_backlog` 故意不授予任何示例 Agent，用于验证越权拒绝和撤权后不泄露旧内容。第二个项目、跨项目绑定与真实外部宿主会话属于后续验收，不由此示例替代。
