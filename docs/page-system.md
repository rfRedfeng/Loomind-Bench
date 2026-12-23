# React 页面接口与操作指南

按[页面 Skill](../skills/loomind-page/SKILL.md)先选最小方案。新页面唯一开发路径为 PageHost 与 React 组件。在线与静态模式见[运行说明](page-system-current.md)。

页面配置由 page.json、binding.json 和 layout.json 组成。新增、移除或修改组件前读取 config_revision，MCP loomind_page_component 使用 revision 参数。HTTP 新增使用请求体 revision，删除使用查询参数 revision。布局单独更新使用 layout_revision，业务数据使用数据 revision。保留已有用户布局，冲突返回草稿重新核对。

## 文件与模块

| 内容 | 位置 |
|---|---|
| 七个内置面板定义及初始布局 | `loomind_bench/page_system/pages/<id>/` |
| 自定义页面定义 | `instance/pages/<id>/page.json` |
| 文件业务数据 | 同目录 `data.json` |
| 数据绑定 | 同目录 `binding.json`，输入名到 JSON Pointer |
| 用户布局 | 同目录 `layout.json`，Grid / Columns 区域 |
| 可安装主题 | `loomind_bench/page_system/themes/*.json`、工作空间 `theme.json` |
| 自定义组件 | `instance/components/<Type>/{component.json,index.tsx,index.js}` |
| 页面宿主、组件、绑定与传输适配器 | `web/src/page-system/` |
| 动态读写及版本检查 | `loomind_bench/core/page_store.py` |
| 内置数据适配器 | `loomind_bench/core/page_runtime.py` |
| HTTP SDK | `loomind_bench/page_system/sdk.py` |

总览、项目列表、实验室、想法、日程、动态、用量均由相同宿主渲染。项目详情保留原入口，连接和设置保留系统管理布局。后端注册表同时驱动路由和导航，不重复维护内置业务页菜单。旧单文件 JSON、JSX 整页仍作为过渡兼容，新增页面使用目录格式。已有用户文件和数据不会因启动服务而被迁移、覆盖或删除。

## 页面格式

```json
{
  "formatVersion": 1,
  "schemaVersion": 1,
  "revision": "1",
  "id": "fitness",
  "route": "/fitness",
  "label": "健身",
  "purpose": "记录训练次数",
  "when": "每次训练结束后更新",
  "schema": {"type":"object","required":["count"],"properties":{"count":{"type":"integer","minimum":0}}},
  "components": [{"id":"count","type":"Metric","props":{"label":"训练次数"},"defaultSize":[3,2],"minSize":[2,2],"maxSize":[12,6]}]
}
```

`data.json` 为 `{"count":12}`，`binding.json` 为 `{"count":{"data":"/count"}}`。旧的实例内 `bind` 继续兼容，新编辑保存到独立绑定文件。绑定不包含接口元数据；空指针 `""` 为整个业务对象，`~1` 表示斜线，`~0` 表示波浪号。缺失路径和类型错误会在对应组件内显示错误，不转换为虚假数值。组件异常由独立 ErrorBoundary 隔离。

```json
{
  "revision": "0",
  "desktop": [{"id":"count","x":0,"y":0,"w":3,"h":2}],
  "mobile": [{"id":"count","x":0,"y":0,"w":12,"h":2}]
}
```

Grid 为 12 列、行高 48px、间距 16px；Columns 每列宽度合计 12，条目高度为固定行数或 `auto`，可通过 `maxH` 设置自然高度的可选上限。页面区域自然顺延，不测量后写回运行时高度。宽窄屏分别保存，每个组件必须恰好出现一次；隐藏使用 `hidden: true` 明确记录，不允许用缺少引用表示隐藏。窄屏使用整行或单列，组件内部依据容器宽度适配。注册表尺寸约束在前端及后端同时生效，实例只可收紧；`maxSize` 第二项为 `null` 表示无限纵向高度。组件库、配置面板和区域工具支持增删、绑定、排序、跨列/跨区域移动与配置导入导出。编辑时按[页面用途与保护范围](architecture-2026-12-09/README.md#editing)核对功能。

## 组件接口

```tsx
import React from 'react';
import type { ComponentProps } from '../../../web/src/page-system/types';
export default function MyWidget({ data, config, refresh, writeData }: ComponentProps) {
  return <div className="text-ink">{/* 展示 data；不另建业务存储 */}</div>;
}
```

组件标准接口在 `types.ts`，可信自定义组件可导入 React。构建器将 React 导入接到宿主的 React 18，组件 IIFE 通过 `window.__LOOMIND_COMPONENTS__[Type]` 注册，不打包第二份 React。TSX 类型检查成功后才构建并原子替换 `index.js`。

`component.json` 声明 `id`、`name`、`version`、`dataSchema`、`defaultSize`、`minSize`、`maxSize`。框架在组件挂载前按 dataSchema 校验输入。使用 loomind_components 或 GET /api/v1/components 发现实例支持的组件。Card 仅为渲染组件。表格 props.columns 为 `{key,label,format?}[]`；format 支持 compact / currency。

## HTTP / MCP / SDK

| 接口 | 内容 |
|---|---|
| `GET /api/v1/pages` | 统一页面注册表，包括系统管理页 |
| `GET /api/v1/pages/:id` | definition、bindings、data、revision、layout、layout_revision、config_revision、capabilities |
| `PUT /api/v1/pages/:id/edit` | `{components,bindings,layout,revision:config_revision}`，三份配置事务提交；冲突 409 |
| `GET /api/v1/theme` | version 2、active、mode、packages、revision |
| `PUT /api/v1/theme` | 保存完整外观配置及读取的 revision；安装/更新/删除主题均通过此入口 |
| `GET /api/v1/pages/:id/data` | 数据、数据版本及 Schema |
| `PUT /api/v1/pages/:id/data` | `{data,revision}`，返回新 revision |
| `GET /api/v1/pages/:id/layout` | 布局和布局版本 |
| `PUT /api/v1/pages/:id/layout` | `{layout,revision}`，返回新 revision |

写操作沿用服务端 write token 和 CSRF 校验，版本冲突返回 409，无 revision 或无效 Schema/布局返回 422。首次创建传 revision 0。数据在 SQLite `BEGIN IMMEDIATE` 事务内校验版本与替换；布局在文件锁内检查 revision 并原子替换。直接 `set_kv('page:...')` 被拒绝。

总览、项目列表、想法、日程、动态、用量从业务表读取，通用数据 PUT 对这六页只读。业务更新优先使用 `loomind_data` 或 HTTP data 操作。实验室和普通自定义页优先读取 SQLite，缺少记录时读取 `data.json` 初值，读取不会隐式入库。

在线宿主监听 SSE，可见页面每 30 秒及窗口重新获得焦点时刷新。数据刷新保留布局草稿。

MCP 的 `loomind_pages`、`loomind_page`、`loomind_page_write`、`loomind_page_layout` 使用相同底层服务。

```python
from loomind_bench.page_system.sdk import PageClient
client = PageClient('http://127.0.0.1:8130', token='...')
page = client.read('fitness')
client.write('fitness', {'count': 13}, revision=page['revision'])
```

## 检查与构建

```bash
loomind page new notes --label 笔记 --config instance/site.json
loomind page check notes --config instance/site.json
loomind layout check notes --config instance/site.json
```

仅在开发自定义组件时另行检查示例工作区与宿主构建。

```bash
loomind component build CustomHeatmap --config examples/page-system/site.json
loomind page check fitness --config examples/page-system/site.json
loomind layout check fitness --config examples/page-system/site.json
cd web && npm run check:theme && npm run build
```

文件工作空间可以在没有 SQLite 的情况下创建、检查和构建：

```bash
loomind build --config examples/page-system/site.json --pages fitness --out /tmp/fitness-site
```

静态版只包含显式选中的页面、这些页面引用的组件、主题及 JSON 定义/绑定/布局/数据，并生成 `export-manifest.json`，记录范围、版本指纹和文件校验值。浏览器不请求 FastAPI；布局只保存在当前浏览器副本。导出标记为 `private_workspace`，包含选中页面数据的全部字段，未做字段级隐私过滤，不能直接当成公开发布包。未指定 `--snapshot` 时使用文件工作区中的数据；此模式不初始化或读取 SQLite。

要导出当前数据库已提交值时，必须显式启用快照：

```bash
loomind build --config instance/site.json --snapshot --pages overview usage --out /tmp/private-snapshot
```

`--snapshot` 通过 `PageStore` 读取每个选中页的最新值，包括内置业务视图和自定义页 KV；必须为每个选中页成功读到数据，否则中止。导出不包含 site.json、数据库、服务端源码或未被选中页面的组件。输出目录已存在时拒绝覆盖。

主题使用可安装的 JSON 包；Schema 为 `loomind_bench/page_system/themes/theme.schema.json`，内置包同时声明浅色/深色配色、背景、字体预设、圆角和阴影。设置页提供安装预览、应用、取消、导出和删除，支持跟随系统。工作空间配置为 `version:2`；旧 `version:1` 迁成独立主题，首次读取不覆盖源文件。静态版本在本地持久化。`check:theme` 同时验证 CSS 语义变量、主题包 Schema 与文本/按钮对比度。

后台更新由 `useLiveRefresh` 连接已有 SSE 通道，合并通知并在断线时重连；隐藏页面暂停，低频轮询兜底。`useApi` 保留相同数据引用，刷新失败显示上次内容；PageHost 不因后台错误卸载组件。编辑草稿和当前阅读选择持续保留。
