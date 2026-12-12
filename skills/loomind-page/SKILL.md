---
name: loomind-page
description: Create or maintain Loomind JSON dashboard pages and reusable TSX widgets, including bindings, themes, grid layout checks and static builds.
---

# Loomind 页面开发

先阅读仓库的 [页面系统接口](../../docs/page-system.md)。页面宿主为 `web/src/page-system/PageHost.tsx`；标准组件按共享 `component-manifest.json` 注册，渲染实现在 `standard/`，可运行例子在 `examples/page-system/`。

## 页面契约

使用 `instance/pages/<id>/page.json` 管理页面（含 Schema、purpose、when、components）；`data.json` 保存文件工作空间业务数据；`layout.json` 只保存 revision、desktop、mobile 网格框。动态业务数据通过 `PageStore` 读取，内置页面适配已有业务表，自定义页面保存到 `site_kv['page:<id>']`。

优先通过已有组件和 JSON 创建页面。标准组件及允许的 Props 以共享清单和组件发现接口为准，不手工维护固定数量；自定义组件需显式声明 `propsSchema` 或 `configFields`，不能覆盖标准组件 ID。`bind` 是相对业务对象的 JSON Pointer；空字符串绑定整个对象，不包含 revision 等接口元数据。组件实例 id 在页面内唯一且稳定。

新增 TSX 组件放在 `instance/components/<Type>/`，声明 `component.json` 的 id、version、dataSchema 以及 defaultSize/minSize/maxSize，`index.tsx` 默认导出遵循 `ComponentProps` 的 React 组件。使用 `data`、`config`、`refresh` 和可选 `writeData`；不要自行 fetch 业务接口、连接数据库或保存另一份业务数据。静态模式不提供 writeData。

组件只安排容器内部内容，使用主题语义变量和 class；外框由宿主管理。处理空数据、窄宽度和滚动。组件代码必须来自可信来源；检查不构成安全沙箱。

## 开发与验证

```bash
loomind page new fitness --label 健身 --config instance/site.json
loomind component build CustomHeatmap --config instance/site.json
loomind page check fitness --config instance/site.json
loomind layout check fitness --config instance/site.json
cd web && npm run check:theme && npm run build
```

`component build` 先用 TypeScript 类型检查，随后编译 IIFE 并原子替换 `index.js`；失败保留上一产物。标准组件的页面不需要额外 TSX。旧 `<id>.json` / JSX 整页保留兼容，新页面采用组件实例机制。

## 数据与布局维护

HTTP、MCP、CLI 和 Python SDK 复用 PageStore 的校验与 revision。组件增删改须使用读取页面得到的 `config_revision`：MCP `loomind_page_component` 传 `revision`，HTTP 新增传 body.revision，删除传 query revision。缺少版本或版本冲突时不能强制覆盖。写入前读取 revision，首次创建传 0，冲突后重新读取并处理修改；不要省略版本，也不要用旧 set_kv 绕过。

正常数据更新只更新数据，不改 page.json、组件源码或布局。已有布局新增/删除组件或调整位置时，保留已有框，先给出变更预览；用户授权后基于最新布局 revision 应用。用户已在本次任务授权的变更无需重复询问。前端提供编辑、取消、导入预览和保存；导入只产生草稿，保存才替换。

静态导出用 `loomind build --out dist --config instance/site.json`，不初始化数据库。动态快照必须显式指定 `--snapshot --pages ...`；检查选定数据可公开后再发布。浏览器静态布局仅本地保存，可导入/导出，不宣称跨设备同步。

交付前验证 Schema、绑定、布局、类型、构建、主题，并实际检查桌面与手机、不同主题，以及业务刷新后布局不变。发布沿用用户的部署方式和授权。
