# 页面运行与单一 React 渲染

当前 React 入口在 `web/src/App.tsx`。普通页面用 `PageHost`、组件和页面数据，系统页面保留 React 路由。旧版 Python 拼装 HTML 路由（`dashboard/routes.py`、`dashboard_view` 与 `web/static/`）已整体移除，React SPA 为唯一界面运行时。新增功能只用[React 页面契约](page-system.md)。

静态导出复用 React 构建与同一组件，保留入口 `index.html`，数据来源切换为文件；机器接口（HTTP / MCP / SDK）、SSE 与采集器协议继续独立服务。
