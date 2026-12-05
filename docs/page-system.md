# 页面系统接口

当前页面使用统一宿主：`page.json → 数据适配器 → JSON Pointer 绑定 → TSX 组件注册表 → 12 列网格`。宽屏、窄屏布局分别保存，只有编辑模式允许拖动或缩放。

## 文件与模块

| 内容 | 位置 |
|---|---|
| 六个内置业务页定义及初始布局 | `loomind_bench/page_system/pages/<id>/` |
| 自定义页面定义 | `instance/pages/<id>/page.json` |
| 文件业务数据 | 同目录 `data.json` |
| 用户布局 | 同目录 `layout.json` |
| 自定义组件 | `instance/components/<Type>/{component.json,index.tsx,index.js}` |
| 页面宿主、组件、绑定与传输适配器 | `web/src/page-system/` |
| 动态读写及版本检查 | `core/page_store.py` |
| 内置数据适配器 | `core/page_runtime.py` |
| HTTP SDK | `page_system/sdk.py` |

总览、项目列表、想法、日程、动态、用量均由相同宿主渲染。项目详情保留原入口，连接和设置保留系统管理布局。后端注册表同时驱动路由和导航，不重复维护内置业务页菜单。旧单文件 JSON、JSX 整页仍作为过渡兼容，新增页面使用目录格式。已有用户文件和数据不会因启动服务而被迁移、覆盖或删除。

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
  "components": [{"id":"count","type":"Metric","bind":"/count","props":{"label":"训练次数"},"defaultSize":[3,2],"minSize":[2,2],"maxSize":[12,6]}]
}
```

`data.json` 为 `{"count":12}`。绑定不包含接口元数据；空指针 `""` 为整个业务对象，`~1` 表示斜线，`~0` 表示波浪号。缺失路径和类型错误会在对应组件内显示错误，不转换为虚假数值。组件异常由独立 ErrorBoundary 隔离。

```json
{
  "revision": "0",
  "desktop": [{"id":"count","x":0,"y":0,"w":3,"h":2}],
  "mobile": [{"id":"count","x":0,"y":0,"w":12,"h":2}]
}
```

固定 12 列，行高 48px，间距 16px；以内容容器宽度 720px 区分宽屏和窄屏。坐标与尺寸必须为整数，不能越界；每种布局可只放置页面定义中的部分组件，也可为空。`hidden: true` 保留位置但不渲染，不参与可见组件的碰撞检查；显示时仍需通过重叠校验。窄屏默认整行堆叠，宽度约束只在桌面执行，高度约束始终执行。编辑模式可添加、隐藏、显示或移除已定义组件，不修改组件类型和绑定。组件声明尺寸用于初始/约束值，页面实例可明确覆盖；外框限制不能替代内部响应式检查。

## 组件接口

```tsx
import React from 'react';
import type { ComponentProps } from '../../../web/src/page-system/types';
export default function MyWidget({ data, config, refresh, writeData }: ComponentProps) {
  return <div className="text-ink">{/* 展示 data；不另建业务存储 */}</div>;
}
```

组件标准接口在 `types.ts`，可信自定义组件可导入 React。构建器将 React 导入接到宿主的 React 18，组件 IIFE 通过 `window.__LOOMIND_COMPONENTS__[Type]` 注册，不打包第二份 React。TSX 类型检查成功后才构建并原子替换 `index.js`。

`component.json` 声明 `id`、`name`、`version`、`dataSchema`、`defaultSize`、`minSize`、`maxSize`。框架在组件挂载前按 dataSchema 校验输入。标准组件为 Metric、DataTable、BarChart、Timeline、Progress、StatusList、Markdown、Card。表格 props.columns 为 `{key,label,format?}[]`；format 支持 compact / currency。

## HTTP / MCP / SDK

| 接口 | 内容 |
|---|---|
| `GET /api/v1/pages` | 统一页面注册表，包括系统管理页 |
| `GET /api/v1/pages/:id` | definition、data、revision、layout、layout_revision、capabilities |
| `GET /api/v1/pages/:id/data` | 数据、数据版本及 Schema |
| `PUT /api/v1/pages/:id/data` | `{data,revision}`，返回新 revision |
| `GET /api/v1/pages/:id/layout` | 布局和布局版本 |
| `PUT /api/v1/pages/:id/layout` | `{layout,revision}`，返回新 revision |

写操作沿用服务端 write token 和 CSRF 校验，版本冲突返回 409，无 revision 或无效 Schema/布局返回 422。首次创建传 revision 0。数据在 SQLite `BEGIN IMMEDIATE` 事务内校验版本与替换；布局在文件锁内检查 revision 并原子替换。直接 `set_kv('page:...')` 被拒绝。

内置页面通过适配已有业务表读取数据，通用数据 PUT 为只读；业务更新继续通过原有 claim/progress/idea 等接口。自定义页面优先读取 SQLite，没有记录时以 `data.json` 初始化读取，不在读操作中隐式入库。宿主每 30 秒、窗口重新获得焦点时刷新，也提供手动刷新；数据刷新不重置布局草稿。

MCP 的 `loomind_pages`、`loomind_page`、`loomind_page_write`、`loomind_page_layout` 使用相同底层服务。

```python
from loomind_bench.page_system.sdk import PageClient
client = PageClient('http://127.0.0.1:8130', token='...')
page = client.read('fitness')
client.write('fitness', {'count': 13}, revision=page['revision'])
```

## 检查与构建

```bash
loomind page new fitness --label 健身 --config instance/site.json
loomind component build CustomHeatmap --config examples/page-system/site.json
loomind page check fitness --config examples/page-system/site.json
loomind layout check fitness --config examples/page-system/site.json
cd web && npm run check:theme && npm run build
```

文件工作空间可以在没有 SQLite 的情况下创建、检查和构建：

```bash
loomind build --config examples/page-system/site.json --out /tmp/fitness-site
```

静态版包含 JSON 定义、布局、数据和编译组件，使用 HashRouter 支持静态子路径和刷新，浏览器不请求 FastAPI。静态布局仅保存当前浏览器副本，支持导入预览和导出；服务器文件保持原样。动态页面必须显式选择快照：

```bash
loomind build --config instance/site.json --snapshot --pages overview usage --out /tmp/public-snapshot
```

构建只复制选定页面、所引用组件产物和可选主题；不复制 site.json、数据库、token 或服务器文件。快照的业务内容仍需由发布者明确选择公开范围。输出目录已存在时拒绝覆盖。

主题继续使用语义 CSS 变量，设置页支持保存本地自定义颜色。可选 `instance/theme.json` 提供工作空间默认颜色。`check:theme` 检查变量缺失、颜色、常用文本对比度和组件硬编码颜色；浏览器验证仍是确认实际溢出与交互的必要步骤。
