# 面板控制、主题与后台更新验收

基准：需求修订稿、用户提供的区域示意图，以及经只读登录检查的原站。实验服务为 `http://localhost:8496/`；自动化写入测试使用 `/tmp/loomind-panel-acceptance` 下的独立数据及 `127.0.0.1:8148`，不改实验服务业务记录。

## 已执行检查

- `npm run build --prefix web`：TypeScript 和生产构建通过。
- `npm run check:theme --prefix web`：三套兼容 CSS 主题及三套可安装 JSON 主题的 Schema、浅/深模式、文字及按钮对比度通过。
- `PYTHONPATH=/tmp/loomind-page-test-deps:$PWD python3 -m pytest tests/test_theme_packages.py tests/test_panel_editor.py tests/test_page_system.py -q`：36 项通过。包括非法尺寸、注册表约束绕过、漏引用、重复实例、列宽、Pointer、类型、版本冲突、空面板、清空绑定及三文件失败回滚。

## 浏览器操作与结果

1. 进入编辑面板，添加指标，依次选择 `/summary/completed`、手动改为 `/summary/projects`：预览由 8 变为 24。
2. 添加进度，分别绑定 `completed` 与 `total`：显示实际比值；预览、保存、刷新后实例与绑定保留。
3. 新增、改绑后取消：组件数恢复，配置版本未改变。
4. 用真实鼠标缩小指标并拖动标题：最小高度保持 2，拖动过程中出现占位；保存逻辑检查边界和重叠。
5. 动态文本从短文增加到 2000、10000 字，再恢复短文：高度为 100、1300、6126、100px；后续同列组件顺延。旁边固定图表始终为 304px，无覆盖。
6. 以 1440×1000、390×844、844×390 检查六个业务页、`/overview` 与 `/p/overview`：全部可达，无横向页面溢出；项目卡片跳转到真实详情并显示操作区。
7. 设置中预览深色、取消，安装自定义 JSON 包，启用、刷新、导出、切回跟随系统、模拟 OS 明暗变化并删除自定义主题：操作通过，导出保留包 ID，系统变化即时生效。
8. 编辑草稿中通过业务 API 更新数据：SSE 自动更新已有卡片，DOM 实例和新增草稿保留。随后模拟后台取数失败：仍显示原内容和编辑草稿，无页面脚本异常。

截图与浏览器结果位于 `/tmp/loomind-panel-results/`：`editor-desktop.png`、`drag-placeholder.png`、`growth-10000.png`、`mobile.png`、`reference-aligned-overview.png`、`reference-aligned-projects.png`、`reference-aligned-ideas.png`、`theme-gallery-light.png`、`theme-install-dark.png`、`results.json`。

## 复核入口

- 页面：编辑面板 → 组件库 → 选中卡片 → 数据绑定 / 展示参数 / 所在区域 → 预览 → 保存面板。
- 主题：设置 → 安装主题包 → 安装并启用；导出现有主题可作为安装模板。
- 规范：[页面系统需求](requirements-page-system.md)、[当前接口](page-system.md)。

既有全仓库套件在本环境的首个 TestClient 生命周期中停滞，已中止；不将其计为通过。上列针对本次变更的 36 项检查及浏览器交互为实际完成的验证范围。

## 实验服务更新

已备份后重启 `localhost:8496`，六个业务页 API 均返回 200；主题接口返回 version 2 和三套主题包。更新前的配置及 SQLite 一致性备份位于 `/tmp/loomind-8496-backup-5996ybsf`。公网原站仅做只读对比，没有部署或业务写入。
