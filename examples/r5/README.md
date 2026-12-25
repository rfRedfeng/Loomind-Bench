# R5 合成示例工作区

基于 InkFrame / IF-07 样例生成隔离工作区，用于界面验收、截图比对与多用户验收。

```bash
PYTHONPATH=/home/redfeng/.local/loomind-dev-deps:. python examples/r5/r5_workspace.py --out /tmp/loomind-r5-example --port 8130
PYTHONPATH=/home/redfeng/.local/loomind-dev-deps:. python examples/r5/r5_workspace.py --serve --out /tmp/loomind-r5-example --port 8130
PYTHONPATH=/home/redfeng/.local/loomind-dev-deps:. python examples/r5/verify_browser.py
```

默认工作区（无鉴权）包含：InkFrame（当前主推项目，第 2 稿待审阅、2 条批注、目标 V3 与样机 R1 裁切差异）、TempoNote与园区能耗看板 · GridPulse两条时间线条目，以及由 `seed.json` 声明的概述、简报、周讯、成果版本、里程碑与历史稿。脚本只在独立目录写入 SQLite 与 `r5/media/` 图片，不触碰现有实例。

在 Python 中可用 `build_workspace(out_dir, port=..., with_auth=True)` 生成多用户验收工作区：
- 用户令牌：`TOKENS['teacher']` 王老师（ink-frame 所有者）、`TOKENS['student_a']` 学生甲（编辑者）、`TOKENS['student_b']` 学生乙（初始非成员）、`TOKENS['owner']` 工作区管理员。
- 受限 Agent Bearer：`agent_builder` / `agent_builder_2`（建板指令领取）、`agent_editor`（可批注不可代签）、`agent_reader`、`agent_outsider`。
- `ink-frame` 在该模式为私有项目，媒体链接、首页列表、文稿与旧 `/api/v1/projects` 都按成员权限过滤。

`verify_browser.py` 会依次运行开放工作区全部交互（场景模板、一句话提案、改期、成员、上传、私密批注、逐条回应与审阅流程）和认证工作区（多用户登录、私密批注隔离、成员增删与撤权、Agent 范围），并输出桌面/手机截图到 `docs/acceptance/r5/screenshots/`。
