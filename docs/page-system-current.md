# React 面板运行方式

[应用入口](../web/src/App.tsx)根据页面注册表生成路由。普通面板通过 [PageHost](../web/src/page-system/PageHost.tsx)渲染。项目详情、数据连接和设置有独立 React 界面。旧版服务端 HTML 模板已移除。

| 行为 | 在线服务 | 静态导出 |
|---|---|---|
| 加载页面 | 从服务端读取页面定义、布局和数据 | 读取导出的工作区清单和页面 JSON |
| 编辑面板 | 按权限显示入口，保存时检查配置版本 | 编辑结果保存在当前浏览器的 localStorage |
| 刷新数据 | SSE 通知、定时刷新与窗口重新聚焦 | 查看导出时的快照，更新源数据后需重新导出 |
| 协作与采集 | 通过服务端接口读写和上报 | 静态文件不提供 MCP、业务写入或采集服务 |

选择实现方式时参考[页面接口与操作指南](page-system.md)。排查两种模式的读写差异可查看[传输适配器](../web/src/page-system/transport.ts)和[在线刷新逻辑](../web/src/hooks/useLiveRefresh.ts)。
