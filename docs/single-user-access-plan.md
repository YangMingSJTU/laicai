# 单用户访问门禁

本轮为单进程应用增加默认关闭的访问门禁。完成登录、业务接口隔离、退出和会话失效处理；不切换日常 0033 服务，不安装代理、TLS 或系统任务，也不扩展金融许可。

## 方案选择

| 方案 | 可行性与效率 | 现有架构适配 | 主要风险 |
| --- | --- | --- | --- |
| 反向代理 Basic Auth | 配置少，依赖代理 | 接口侵入少，但没有产品内会话体验 | 退出与凭据缓存不直观，须先决定代理部署 |
| 签名 Cookie | 实现较短，无会话存储 | 适合多实例 | 单次撤销需另加状态，签名密钥生命周期更复杂 |
| 进程内随机会话 | 无依赖或迁移，需实现有界会话表 | 最符合当前单用户、单进程入口 | 重启要求重新登录，不能用于多 Worker／多实例 |

选择进程内随机会话。这里的简单是减少持久状态和运行组件，不省略服务端校验。密码使用 Python 标准库 scrypt 固定成本 `N=2^17,r=8,p=1`，只配置带盐 verifier；生成器交互读取密码，不接受命令行明文。会话与 CSRF 值各用 32 随机字节；Cookie 为 host-only、HttpOnly、SameSite=Strict、Path=/，HTTPS 还要求 Secure。依据：[OWASP 密码存储](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)、[会话管理](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)。

## 服务端边界

`LAICAI_AUTH_ENABLED` 默认为 false。启用时要求唯一规范 `LAICAI_AUTH_ORIGIN` 和 `LAICAI_AUTH_PASSWORD_HASH`，配置缺失或非法不得退回免登录。HTTP 只允许回环 origin；HTTPS 要求真实 ASGI HTTPS scheme，不信任转发头。本轮没有配置反向代理或验证公网 TLS。

仅 SPA 空壳及构建资源可匿名读取，业务 API、下载、runtime、ready、OpenAPI 和未知路径统一受保护。`HttpSafetyMiddleware` 在门禁外层，继续控制静态错误、请求 ID 和安全日志。登录状态不代表数据库健康、行情许可、模拟许可或远程写入权限；原本机写入 guard 保留。

认证接口均 no-store：

- `GET /api/v1/auth/session`：闭合五字段 `contract/mode/state/csrf_token/expires_in_seconds`；匿名只返回模式与未登录状态，不读数据库。状态读取不延长闲置期限。
- `POST /api/v1/auth/login`：最多 1024 字节、仅含 password 的 JSON，精确 Origin 和 `X-Laicai-Request: same-origin`。全局每 60 秒最多五次尝试，实际 KDF 并发最多一个；取消不能提前释放仍在运行的 KDF。
- `POST /api/v1/auth/logout`：空 JSON、当前会话、精确 Origin 和会话绑定的 `X-Laicai-CSRF`；撤销当前会话并清 Cookie。

其余写请求也检查 Origin、CSRF 与跨站元数据，拒绝重复或歧义头，不依据 Host 自行推导可信来源。服务端只存会话 token 摘要；最多八个会话，绝对八小时、无已认证业务 HTTP 请求三十分钟到期，使用单调时钟。业务轮询也计请求活动，并非键鼠无操作锁屏；前端仍按原会话 DTO 的保守期限锁定本页。重登换 token，重启撤销全部会话和内存限流。该限流不等于公网抗攻击能力。CSRF 原则见 [OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)。

认证开启时的受控响应覆盖 `X-Frame-Options: DENY`、`Content-Security-Policy: frame-ancestors 'none'`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`。这些是门禁内的页面／API响应保护，不扩成完整CSP或HSTS；外层HttpSafety意外500仍按原固定JSON合同，不据此声称同样四头覆盖。

## 页面与请求生命周期

构建 HTML 必须带唯一 `laicai-access-client=single-user-session/v1` capability meta；服务端在创建应用时有界读取并冻结 HTML，校验后注入固定 `laicai-access=password` meta，不包含秘密。旧构建缺少 capability 时拒绝开启认证，而不是让旧页面忽略门禁。页面先检查会话，未准入时不挂载 App；开发模式可显式设置 `VITE_LAICAI_AUTH=1`。标记只控制界面，删除它不能绕过服务端门禁。缺失、非法或失败的受保护会话响应都不放行。

每次准入建立独立 QueryClient 和请求 epoch。显式 apiFetch 仅处理同源 `/api/v1`，不替换全局 fetch；当前会话的 401 才能锁门，旧 epoch 迟到响应不得进入业务成功回调。退出先隐藏私有页面，再清理只读缓存；不取消或重放已提交写入。退出网络失败显示状态未确认，已提交操作须登录后核对。密码及令牌不进 URL、storage、日志或验收产物。

Cookie 是浏览器内的认证凭据，CSRF 只留 JavaScript 内存；“不写页面存储”不等于没有 Cookie。退出清屏仅保证当前 document，其他已打开标签页在下次 401 或原保守期限前可能保留旧 DOM。Cookie 按 host 而非 port 隔离，本机 HTTP 不能防同 host 的恶意服务或已控制本机用户的程序。没有跨标签即时撤销广播、MFA、密码找回或持久登录审计。

现有有限备份配置仍使用原白名单，不保存认证 verifier、会话或认证策略。认证配置须另行安全管理；恢复库不会自动启动服务，不能把既有库恢复证据扩成认证服务恢复。完整服务器交付还要验证非秘密访问策略与私密配置的独立恢复步骤。

登录卡片沿用现有蓝灰主题，保留一个密码输入和主要动作，不填充假行情。真 320px 页面检查文字、按钮及展开错误的实际几何；控件至少 44px。

## 启动与验收

当前 `local-runtime/v2` 包含非秘密访问策略指纹；正常 PowerShell 启动／复用通过原私密票据内独立机器凭据核验两个受保护 GET，不公开 runtime/ready，也不创建浏览器会话。原30秒启动预算、双原生进程与唯一监听者核验保留；配置／verifier变化拒绝复用，停止只认原票据，不依赖当前配置。入口仅支持精确 `http://127.0.0.1:PORT`；HTTPS和代理须独立实现，见[启动方案](auth-local-runtime-plan.md)。只有一个当前v2版本，不增加旧协议兼容。

先验配置、会话、恶意头、限流、取消及前端迟到响应，再进行实际 TCP 到新构建页面的登录、读取、退出、重启验证。敏感响应只保存实际字节长度和哈希，不保存 token、Cookie 或密码；禁用包含输入内容的浏览器 trace。无数据库验收只能证明访问边界，不能冒充 PostgreSQL、Worker、财务或源数据全栈验收。

Playwright 的失败上下文也可能保存 password 输入值或 matcher 中的 Cookie。该验收同时使用 `PLAYWRIGHT_NO_COPY_PROMPT=1`、静态失败包装和闭合 reporter，保留实际失败退出与计数，不保存原错误。单独用合成口令／Cookie 真实失败验证这条边界。正常响应必须取得实际 body 哈希，采集失败不能靠延长测试期限或假设计划响应来通过。

密码模式启动的[独立新库正常链](acceptance-auth-local-runtime-20261025.md)覆盖三次启动／复用／停止、匿名及窄机器凭据边界、正常登录和重启失效，不是本页原无库四宽证据的改标。后续独立单元仍包括TLS与受控代理、明确登录审计合同、认证配置独立恢复、系统计划激活、凭据轮换协调与完整T20验收。
