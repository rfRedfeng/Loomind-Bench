# 安装、连接与恢复

已有工作空间只需核对服务与配置路径。新安装使用 Python 3.11+，从源码根目录执行。仓库含预构建界面，常规使用无需重建前端或启动模型。

## 1. 建立环境

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
source .venv/bin/activate
loomind --help
```

Windows PowerShell 使用 `py -3.11 -m venv .venv`、`.venv\Scripts\python.exe -m pip install -e .`，下文的 loomind 替换为 `.venv\Scripts\loomind.exe`。

## 2. 选择一种初始化方式

本机演示仅使用虚构数据。下列两组命令分别使用新目录。不要给已有工作空间重复导入演示数据。

```bash
loomind init --demo --out instance/try
loomind doctor --config instance/try/site.json
loomind serve --config instance/try/site.json --host 127.0.0.1 --port 8130
```

访问 [React 工作台](http://127.0.0.1:8130/) 和 [健康检查](http://127.0.0.1:8130/healthz)。按 Ctrl+C 停止前台进程。

建立个人实例时先初始化，配置完成后再启动。

```bash
loomind init --out instance/personal
```

默认 site.json 从示例生成，auth.enabled 为 false。使用本机编辑器修改新实例的 auth 配置，开启 enabled 并设置独立随机 user_token。可在本机用密码管理器生成。需要 Agent 时再配置 agents 下的独立账号、token、role 和 resources，先给 read 和必要资源，例如 projects。旧 read_token、write_token 和 collector_tokens 都必须与其他凭据分开。限制配置文件读取权限，令牌不写入页面、共享命令或版本库。

```bash
loomind doctor --config instance/personal/site.json
loomind serve --config instance/personal/site.json --host 127.0.0.1 --port 8130
```

用浏览器用户令牌登录，并验证未登录访问私有接口会被拒绝。更换端口时同步配置 base_url 和客户端地址。配置修改后重启。开放远程访问前另行确认访问主体、受保护的传输和允许的主机，禁止直接公开演示实例。

## 3. 接入已有服务

- 在支持 Streamable HTTP 的宿主添加 `http://127.0.0.1:8130/mcp`。启用鉴权时使用宿主的凭据设置传入 Agent Bearer 令牌。浏览器登录令牌只用于用户会话。
- 可信本机 stdio 宿主将命令设为虚拟环境内 loomind 的绝对路径，参数依次为 mcp、--config 和 site.json 的绝对路径。当前 stdio 使用写角色，受限只读接入请用 HTTP。
- 列工具，再用 loomind_data 的 list 查询可见资源，读取一条授权记录。验证只读凭据不能修改记录。健康检查成功不能替代实际调用。
- 可选[采集器](plugins/README.md)先 dry-run。[模型能力](docs/semantic-discovery.md)只在确认数据范围和端点后启用。周期整理交由外部宿主安排。

## 4. 升级、备份与排障

记录当前代码版本、启动命令和 doctor 显示的数据库位置。停写并关闭访问同库的进程后，备份实例目录、另行配置的数据库、页面、附件、组件及外部文件。配置与凭据受限保存。在隔离副本验证读回、布局和权限，再切换。回退时恢复匹配版本的程序和数据，先核对切换后新增记录。

页面空白先查 /healthz、配置路径与 webdist/index.html 引用的资源。源码开发需要重新构建时在 web 目录执行 npm ci 和 npm run build。MCP 不可用时核对宿主传输方式、授权和工具发现。数据库路径异常时停止写入，避免误初始化新库。
