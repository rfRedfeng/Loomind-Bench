# Loomind-Bench 与 ChatGPT 共用 MCP 的 OAuth 2.1 适配方案

2026-12-26 · 设计评估原稿；同日已按本方案方向完成实现，实际接口与设计原稿的差异见文末「实施记录」。依据本地 9f7c619 及当前工作树、8130 只读服务探测、隔离基线测试和 [OpenAI 插件认证指南](https://developers.openai.com/plugins/build/auth)。本方案独立于 R7 登记工具的产品开发。

## 1. 最小改造结论

**保留现有 FastAPI 中唯一的 `/mcp` 路由、Streamable HTTP 子应用、会话管理器和工具注册表。** 在现有 ASGI 鉴权包装器中增加一个可选 OAuth Bearer 解析器。同进程增加独立的 OAuth 授权路由，复用 Bench 登录会话及项目授权，使用 OAuthLib 处理授权码与 PKCE。首版选预配置客户端和本地不透明令牌。

| 客户端 | 凭证入口 | 进入现有 MCP 时的身份 |
| --- | --- | --- |
| Codex、Gemini、现有脚本 | 原静态 Bearer，保留已有配置和权限 | 原 `agent:…` 或 `legacy:reader/writer` |
| ChatGPT 自定义插件 | 授权码 + PKCE 后取得的短期 Bearer | 绑定用户授权的独立 Agent 主体，权限不超过用户、应用与此次同意的交集 |
| 浏览器用户 | 原 `/api/v1/login` 和签名 Cookie | 在授权页面登录和同意，不让 Cookie 直接访问 MCP |

所有调用同一个工具集、同一个工作区。凭证决定权限，客户端名称不决定权限。无需第二个 MCP 服务、静态令牌代理、账户同步、JWT 签名服务或新增业务工具。OAuth 默认关闭。旧版 Codex、Gemini 配置无需改动。

**运行前提。** 本机 8130 的 `/api/v1/session` 返回 `auth_enabled=false`，当前请求按开放服务身份执行，个人工作区模式与登录开关互相独立。此环境不能直接暴露给 ChatGPT。后续在单独的 HTTPS 验收域名启用现有认证、配置有效浏览器用户与静态客户端凭据，再启用 OAuth。若 OAuth 开启而主认证关闭、没有可登录用户、公共地址非法或密钥缺失，启动应明确失败，不允许回退到开放写入。

## 2. 源码检查

| 代码位置 | 现状及设计影响 |
| --- | --- |
| [web/server.py](../loomind_bench/web/server.py) 的 create_app、lifespan、精确路由 | 创建一次 MCP 和 Streamable HTTP 应用，生命周期中启动 manager。GET、POST、DELETE、OPTIONS 经过 MCPAuthASGIApp。新增发现和授权路由要早于 SPA 兜底，避免 well-known 被返回为 HTML。保留精确路径，不能用重复 mount 改写前缀 |
| [web/auth.py](../loomind_bench/web/auth.py) 的 _extract_asgi_auth 与 MCPAuthASGIApp | 目前开放模式返回 write，受保护模式支持静态 Bearer 以及历史 k 参数，OPTIONS 单独处理，401 仅带 Bearer。现有逻辑先算角色再解析一次主体。OAuth 分支应一次生成完整主体，再进入共用的 ContextVar 设置及 finally 复位 |
| [agent/mcp.py](../loomind_bench/agent/mcp.py) | 通过 auth_role_var、auth_principal_var、auth_actor_var 传递权限。_require_write 检查角色，部分操作直接使用主体授权，_require_workspace 要求全局范围。不能只设置 role。保持工具名称、描述、参数、结果、注解、资源及传输配置不变 |
| [core/identity.py](../loomind_bench/core/identity.py) | principal_for_token 已处理实名 Agent 和共享读写凭证，Principal 含 ID、kind、permissions、resource_grants、source 和显示名。保留静态实现，OAuth 构造同一类型。禁止把 OAuth 用户令牌映射成 service:open 或 legacy:writer |
| [config.py](../loomind_bench/config.py)、[web/user_session.py](../loomind_bench/web/user_session.py)、[登录页](../web/src/pages/Login.tsx) | user_token 或 users 经 API 换取签名 Cookie，session_user 返回用户 ID。浏览器授权沿用现有登录处理、会话过期和用户身份，不将用户原始令牌发给插件。当前登录页只执行 onDone，需支持安全恢复授权事务 |
| [core/r5_store.py](../loomind_bench/core/r5_store.py) 的 role_for、can 与 [core/r6_store.py](../loomind_bench/core/r6_store.py) 的 is_human_approver | 人的项目角色按成员关系判断，Agent 按权限与资源范围判断。读写范围是整个 Principal 级别。把人的所有项目与最高角色简单合并可能造成越权。人类专属审批继续由现有规则决定 |
| [pyproject.toml](../pyproject.toml) 与 [SDK 装配](../loomind_bench/agent/mcp.py) | 声明 mcp>=2.0.0，代码兼容 MCPServer 与 FastMCP。实测 8130 /healthz 为 FastMCP 1.26.0、最新协议 2025-11-25，tools/list 返回 21 个工具。OAuth 适配不顺带升级 SDK，不切换协议 |

实际 SDK 的 MCP 授权辅助模块提供部分元数据和路由支持，但两代 SDK 的可用接口需分别证明。选独立 OAuthLib 适配器，减少与 SDK 内部授权处理器的耦合。不要同时开启两层 Bearer 认证。

## 3. 发现、注册与授权

以下 URL 为示例。显式配置固定公共地址，不根据来路 Host、Forwarded 或任意返回地址推断 issuer。反向代理应保留 Authorization、WWW-Authenticate、MCP 头和流式响应，正确传递可信 HTTPS 协议。核对 allowed_hosts、同源登录与 Origin 检查。无需开放任意来源携带浏览器 Cookie。

| 路由 | 行为 |
| --- | --- |
| `/mcp` | 公共资源标识固定为 `https://bench.example.com/mcp`，继续使用现有方法和内容协商 |
| `GET /.well-known/oauth-protected-resource/mcp` | RFC 9728 路径型资源发现。再提供无路径的 `/.well-known/oauth-protected-resource` 兼容入口，两者返回同一资源的 JSON |
| `GET /.well-known/oauth-authorization-server` | RFC 8414 授权服务器发现，issuer 为 `https://bench.example.com` |
| `GET /oauth/authorize`、`POST /oauth/consent` | 校验客户端与请求，恢复浏览器登录，显示项目及权限，签发一次性授权码或拒绝 |
| `POST /oauth/token` | 表单交换授权码或轮换刷新令牌，不依赖浏览器 Cookie |
| `POST /oauth/revoke` | 撤销授权，另提供同源登录用户断开连接操作，撤销对应令牌族 |

未认证请求在 OAuth 开启时应收到以下挑战。OAuth 关闭时保留现有响应。参照 [MCP 授权规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) 和 [RFC 9728](https://www.rfc-editor.org/rfc/rfc9728.html)。

```http
HTTP/1.1 401 Unauthorized
WWW-Authenticate: Bearer resource_metadata="https://bench.example.com/.well-known/oauth-protected-resource/mcp", scope="bench.read"
```

受保护资源元数据示例

```json
{
  "resource": "https://bench.example.com/mcp",
  "authorization_servers": ["https://bench.example.com"],
  "scopes_supported": ["bench.read", "bench.write"],
  "bearer_methods_supported": ["header"]
}
```

授权服务器元数据示例。以预配置的机密客户端、双方确认支持 client_secret_basic 为例。若管理端要求 client_secret_post，则改为双方实际配置的方式并禁止记录请求体。仅声明实际可用能力。

```json
{
  "issuer": "https://bench.example.com",
  "authorization_endpoint": "https://bench.example.com/oauth/authorize",
  "token_endpoint": "https://bench.example.com/oauth/token",
  "revocation_endpoint": "https://bench.example.com/oauth/revoke",
  "response_types_supported": ["code"],
  "grant_types_supported": ["authorization_code", "refresh_token"],
  "code_challenge_methods_supported": ["S256"],
  "token_endpoint_auth_methods_supported": ["client_secret_basic"],
  "revocation_endpoint_auth_methods_supported": ["client_secret_basic"],
  "scopes_supported": ["bench.read", "bench.write"],
  "authorization_response_iss_parameter_supported": true
}
```

**注册选择。** 首版只为固定工作区预配置一个 ChatGPT 客户端，保存 client_id、认证方式、凭证引用、精确回调集合、可申请 scope 上限和启用状态。客户端 secret 与用户登录令牌、Agent 静态令牌完全分离。若采用预配置公共客户端则显式配置 none，S256 仍然必需。部署前先在目标 ChatGPT 管理页确认预配置入口及双方共同的认证方式。无此选项时单独评估 CIMD 或受限 DCR，不能宣称已经兼容。

- 以 [OpenAI 管理页显示的确切回调](https://developers.openai.com/plugins/build/auth) 为准，禁止前缀、通配符和自动补尾斜杠。支持 [RFC 9207](https://www.rfc-editor.org/rfc/rfc9207.html) 时，在所有允许重定向的成功与错误响应中都带与元数据逐字相同的 iss，才可声明上述 true。符合条件的连接可使用 `https://chatgpt.com/connector_platform_oauth_redirect`，其他连接可能使用 `https://chatgpt.com/connector/oauth/{callback_id}`。后者只是格式，不能直接配置占位符。回调非法时本地报错，绝不跳转。
- 公开多客户端场景可另行支持 OpenAI 推荐的 CIMD，严格校验可信文档来源、客户端 ID 与回调。DCR 仅在确有需求时实现注册、限流和客户端生命周期。预配置模式不发布 registration_endpoint 或 CIMD 支持标记。无需 OIDC、企业邮箱域验证、多账户 profile 工具或插件商店发布流程。

**一次授权的完整时序**

1. ChatGPT 发现资源与授权服务器，提交 code 请求，包含 client_id、精确 redirect_uri、state、scope、resource、code_challenge 和 S256。校验重复参数、资源和回调，拒绝隐式、密码、客户端凭证等其他授权路径。
2. 将已校验请求保存在短期授权事务中，浏览器只持有不可猜的一次性事务引用。没有有效 session_user 时走现有登录 API。恢复时仅允许站内固定授权页，重新核实用户和事务绑定，不能接受任意 next URL。为降低改动，可由 OAuth 路由提供极简同源授权页，调用现有登录接口，不修改 SPA 登录流程。
3. 同意页列明客户端、账户、具体项目、读取与写入范围、是否持续访问。POST 使用同源检查、现有 CSRF 机制与一次性事务校验，重新读取最新授权。拒绝返回 access_denied。成功或错误均原样返回客户端 state。仅向已验证的回调发送一次性 code 和必要响应参数。
4. 令牌端核对客户端身份、授权码、回调、S256 verifier 和相同 resource。明确拒绝缺失 PKCE、plain 及资源不匹配。授权请求与换码请求按 [RFC 8707](https://www.rfc-editor.org/rfc/rfc8707.html) 绑定唯一资源。授权码的消费与令牌写入同一事务完成，竞争换码只有一次成功。
5. 返回 Bearer access_token、expires_in、获批 scope，按策略返回 refresh_token。令牌响应禁止缓存。后续请求使用 `Authorization: Bearer …`；每次请求重查有效性及当前授权。刷新不得扩权或切换资源，缺省时沿用原绑定。已经同意的项目范围不能由后续工具参数扩大。

## 4. 凭证、权限及兼容边界

**独立存储。** 首版复用 SQLite 技术栈，在实例目录以独立授权库保存事务、客户端引用、用户同意、授权码与令牌族。服务端使用高熵不透明凭证，库中存不可逆摘要及必要元数据，不保留可直接使用的原文。建议授权事务 10 分钟、授权码 60 秒、访问令牌 15 分钟、刷新期 30 天，均为待压测的配置建议。登录 Cookie 密钥不用于 OAuth。

- 每个授权绑定 issuer、资源、客户端、稳定用户 ID、授权项目、scope、有效期、撤销状态和授权版本。不透明令牌由同一服务查库验证，不接收任意第三方 JWT。若将来采用外部 JWT 授权服务器，再独立加入固定 issuer、签名算法、JWKS、aud、有效期及撤销校验。
- 刷新按事务单次轮换，旧令牌重用撤销关联令牌族。用户解除连接、用户失效、撤销项目权限或凭据重置后，旧授权应立即失效或收窄。浏览器退出与取消插件授权区分展示。日志不得包含 code、明文令牌、verifier、Cookie、客户端 secret 或包含以上内容的完整 URL。参考 [RFC 9700](https://www.rfc-editor.org/rfc/rfc9700.html)。
- OAuth 关闭时走原包装器。开启时仍由原静态解析器精确匹配合法静态 Bearer，包括命名 Agent 的资源限制。OAuth 访问令牌使用预留命名空间，启用时检查配置碰撞。OAuth 失败不得回退为开放写入、Cookie 或查询令牌。历史 k 仅保留原静态路径，不支持通过 URL 携带 OAuth。歧义凭据拒绝，旧客户端不混发凭据时语义不变。
- 无凭证、过期、撤销、无效资源的 OAuth Bearer 返回 401 和发现挑战。能在传输层判定的有效令牌缺少必需范围时返回 403 与 insufficient_scope。认证服务不可用应拒绝 OAuth，明确区分暂时故障，不影响合法静态 Bearer。OPTIONS、现有成功流式响应、其他业务路由和静态认证关闭开关维持原行为。

**映射原则。** 先重建登录用户当前权限，再与客户端上限、用户同意范围、令牌 scope 及项目成员角色取交集。由认证适配器产生稳定的 `Principal(kind="agent", source="oauth")`，ID 绑定工作区、用户和客户端授权关系，在刷新时稳定，跨用户隔离。审计保留授权人、客户端和执行主体。by 与 X-Loomind-Actor 仅作显示。一次性注入 role、actor、principal，在 finally 全部恢复，包括断流和异常。绝不将 human、admin、service 或 confirm 授予插件。

| 配置 | 映射与限制 |
| --- | --- |
| bench.read | 仅 read 与允许的明确资源，按项目核实可读权限 |
| bench.read + bench.write | 仅在当前仍可编辑且用户同意的项目上赋予读写。不能让只读用户借同意页获得写权限 |
| 混合角色 | Principal 的权限是全局集合。首版限定一次授权为一个项目或同等权限的项目组。禁止将只读项目和可写项目合成一个 write 主体。降权后重新计算，不能沿用缓存的写权限 |
| 工作区级工具 | 若要覆盖 `_require_workspace()` 的旧工具，必须由具备完整授权的所有者显式选择独立的工作区范围，并确认全部可见资源。默认项目级授权永不补星号。不能通过项目授权推断数据集、页面或跨项目复用权限 |

**相同能力的验收口径是同等授权下行为一致。** `loomind_work`、`loomind_app` 等同一工具含多种读写 action，不能靠工具名区分权限。原有业务拒绝仍走原 MCP 错误和权限规则。首版不解析或缓冲 JSON-RPC 请求体来重写工具结果，不新增 securitySchemes、profile 工具或工具级重新授权消息。读范围不足时在连接管理中重新授权，不承诺自动按工具弹窗。若目标宿主要求额外工具元数据，应明确报告约束冲突，不能静默修改工具定义。

## 5. 最小文件改动与依赖选择

以下均是未来建议，本轮没有新建认证模块或安装依赖。

| 文件 | 责任 |
| --- | --- |
| `pyproject.toml` | 增加可选依赖组 oauth。建议以 `oauthlib==4.0.1` 做首次兼容评估，实施时复核维护版本、Python 矩阵和锁定策略 |
| `loomind_bench/config.py` | 可选 OAuth 配置与启动校验，公共 issuer、资源 URL、预配置客户端、范围、有效期、存储位置、密钥引用。默认关闭 |
| `loomind_bench/web/server.py` | 按开关注入独立适配器并在 SPA 前挂载授权与发现路由。复用现有 MCP 实例、精确路由与 manager |
| `loomind_bench/web/auth.py` | 只在 MCPAuthASGIApp 增加可选解析入口与挑战，统一设置/清理三项上下文。静态路径仍可单独运行 |
| 拟新增 `loomind_bench/oauth/routes.py` | FastAPI 到 OAuthLib 的请求和响应适配、登录恢复与同意页、发现文档、撤销接口。授权端处理表单，MCP 请求体不经过这里 |
| 拟新增 `loomind_bench/oauth/provider.py` | 使用授权码专用服务器及 RequestValidator，控制客户端、回调、S256、state、iss、resource、scope、令牌发行和轮换 |
| 拟新增 `loomind_bench/oauth/store.py`、`principal.py` | SQLite 事务与清理、验证令牌、查用户当前授权并构造原有 Principal。只读调用现有身份与权限服务 |
| 拟新增 `tests/test_mcp_oauth_*.py` 和部署说明 | 发现、授权、并发、撤销、客户端和工具兼容矩阵，关闭和回退演练 |

**库的边界。** [OAuthLib 的授权码服务器](https://oauthlib.readthedocs.io/en/latest/_modules/oauthlib/oauth2/rfc6749/endpoints/pre_configured.html) 可复用 code、refresh 和 Bearer 协议处理。通过 [RequestValidator](https://oauthlib.readthedocs.io/en/latest/oauth2/validator.html) 对接现有存储，必须强制 PKCE，显式只允 S256，不能依赖库对缺省方法的处理。参见 [授权码实现](https://oauthlib.readthedocs.io/en/latest/_modules/oauthlib/oauth2/rfc6749/grant_types/authorization_code.html) 和 [PyPI 发布信息](https://pypi.org/project/oauthlib/)。发现文档、资源绑定、授权事务、令牌族和权限映射仍由适配器负责。同步校验与 SQLite 操作安排在受控线程执行，不阻塞事件循环。

若未来已经有组织统一 IdP，可把同意与令牌发行移交给外部授权服务器，只保留资源服务器验证和用户映射。当前独立工作台优先复用已有登录，避免额外部署身份系统。此次不改 agent/mcp.py、工具注册、业务存储、原登录签名逻辑、Web API 的 Bearer 规则或 stdio 入口。

## 6. 验收顺序及退出条件

| 阶段 | 必须看到的证据 |
| --- | --- |
| O1 冻结基线 | 分别在当前可运行 SDK 与依赖声明对应的环境记录版本、协议、静态只读和读写凭证结果。保存完整 tools/list，按名称排序后逐份比较定义，包含描述、schema、注解与元数据。OAuth 关闭时不引入可选库依赖，既有测试行为与关闭前一致 |
| O2 发现与登录 | HTTPS 下从无凭证 /mcp 获得 401 挑战，两个资源发现 URL 与 AS 发现返回 JSON。resource 精确带 /mcp，issuer 一致。现有登录、拒绝同意、CSRF、非法回调、错误客户端、错误资源、缺失或错误 PKCE 均有明确结果。有效的回调错误也带正确 state 与 iss |
| O3 兑换与撤销 | 有效授权码只可成功一次，并发换码和并发刷新不产生两组有效凭证。错客户端、错资源、错误 verifier、令牌过期或被撤销均不能执行工具。刷新不扩权。令牌和授权链接不进入日志 |
| O4 权限与并发 | 两个用户、两个项目、两种客户端并行访问。同等授权下读写行为一致。读令牌不能写入，项目凭据不能调用全局工具，撤权后立即失效，人工验收不可代签。SSE 断开、异常及取消后上下文不串请求，原 Cookie 不能单独访问 MCP |
| O5 真实宿主 | 用设置页实际显示的回调和认证方式连接 ChatGPT，完成登录、授权、工具发现、读取、受控写入、刷新和断开。同时用原 Codex、Gemini 静态配置访问同一 /mcp，复查初始化、JSON/SSE、工具描述与副作用。工具集按实施前真实基线比较，不能把未来 R7 新工具混进认证改造 |
| O6 回退 | 停止签发，撤销既有授权，关闭 OAuth 后保留原主认证和静态凭据，确认旧 OAuth Bearer 不再可用，业务数据与活动任务未改变。不得以关闭主认证来回退 |

**本次已查明的基线。** 复跑了 [浏览器与 AI 凭据隔离](../tests/test_user_session.py)、[受限 MCP 身份](../tests/test_r0_hardening.py)、[个人模式审批](../tests/test_r6_architecture.py) 和 [MCP 发现测试](../tests/test_ai_channel_phase_a.py) 中的四个定向用例，前三项通过。第四项的未登录 401 断言通过，静态读凭证请求 server/discover 时，SDK 1.26.0 未返回测试预期的 result.supportedVersions。该 JSON-RPC 方法与 OAuth 的 HTTP well-known 发现分开验收。没有运行 OAuth 流程、连接真实 ChatGPT 宿主、实施公网配置或更换 SDK。

## 实施记录（2026-12-26，以本节为准）

本方案已实现于 `loomind_bench/oauth.py`（`LoomindOAuthProvider`、`create_oauth_adapter`），默认关闭，配置在 `site.json` 的 `oauth` 段。与上方设计原稿的差异：

- **传输与存储**：直接复用已安装 `mcp.server.auth` 的 `create_auth_routes` / `create_protected_resource_routes` 路由原语；状态用独立 SQLite `oauth.db`，授权码/访问令牌/刷新令牌只存 SHA-256 哈希。实现没有引入 OAuthLib；支持动态客户端注册（RFC 7591），不是设计原稿里的「预配置客户端」。
- **根路径端点**：`GET /.well-known/oauth-protected-resource`、`GET /.well-known/oauth-authorization-server`、`/authorize`、`/token`、`/register`、`/revoke`、`/oauth/login`、`/oauth/consent`。资源标识与 issuer 均可配置；示例生产部署用独立三级域名根路径作为 MCP 入口，因此不采用设计原稿中的 `/mcp` 路径型 PRM。
- **授权**：Authorization Code + PKCE S256；登录页复用现有 `user_token`/静态 token 校验，浏览器 OAuth 会话 cookie 与主站登录 cookie 分开（`loomind_k_oauth`，path `/oauth`）；scope 固定为 `loomind.read` / `loomind.write`，读角色不能批准写 scope；刷新令牌轮换并撤销同一令牌族；`/revoke` 支持撤销。
- **接入**：`MCPAuthASGIApp(inner_app, config, oauth_verifier=...)` 保持静态 Bearer 与原有工具完全不变；`web/server.py` 的 `spa_shell` 跳过 OAuth 路径，避免返回 SPA 壳；`oauth.enabled` 可一键回退。
- **验证**：`tests/test_oauth_flow.py` 为隔离端到端回归（临时配置/临时库，无真实凭据），覆盖元数据、401 挑战、DCR 拒绝/成功、PKCE 错误/成功、授权码、22 个工具、静态 Bearer、refresh 轮换与 revoke。
