# 本机 AI 连接器

网页仍然免登录。这个可选连接器运行在**浏览网页的电脑**上，复用该电脑已经生效的 Codex、Antigravity 或 Qoder 原生配置和登录；不会把服务器电脑的模型账号开放给访客。本批只做工具接入与连接验证；Codex保留固定短句测试，尚未接入股票分析。

需要 Node.js 22.12+ 和所选工具的原生CLI。连接器0.2.0支持下表版本，其它版本明确提示未支持，不自动升级或切换账号。cc-switch 只要已经切换了 Codex 的当前配置，就可由 Codex 原生读取其认证。连接器不读 cc-switch 数据库、不复制认证文件、不修改 Codex/cc-switch 配置。

| 工具 | 当前准入版本 | 网页验证范围 |
| --- | --- | --- |
| Codex | 0.144.4 | 固定短句模型响应，沿用原App Server隔离 |
| Antigravity | 1.5.26 | 官方ACP连接／会话验证，不发送模型提示词 |
| Qoder | 1.1.107 | 官方ACP运行时连接验证，不发送模型提示词 |

三者是运行时工具，实际模型由原工具配置决定。没有安装或尚未登录时会显示对应状态，不会自动转用其它工具。网页“AI 连接”先选择工具，再检测和配对；切换不调用模型。Antigravity／Qoder的连接验证不证明模型响应、配额或股票分析能力。

从仓库根目录运行：

```powershell
npm --prefix ai-connector ci
./scripts/start-ai-connector.ps1
```

也可直接运行 `npm --prefix ai-connector start`。启动窗口显示 10 分钟有效的一次性配对码，在网页“AI 连接”里输入即可。输入 `new-code` 换码，输入 `stop` 或按 Ctrl+C 退出。只检查安装与配置可运行 `npm --prefix ai-connector start -- --check`，不发送模型请求。进程退出后所有连接令牌、任务结果失效，再启动需要重新配对。

本地开发需显式添加来源，例如 `npm --prefix ai-connector start -- --allow-origin http://localhost:5173`。没有任意网址、端口或命令的网页设置。原生 CLI 不在标准位置时可在启动命令中指定 `--codex-path`／`--antigravity-path`／`--qoder-path <绝对路径>`；不会运行 `.cmd`/PowerShell 包装脚本。

2026-12-08 真实公网页面核验已通过检测、配对和原生会话初始化，并修复默认OpenAI保留ID覆盖及hook状态元数据误判。当前本机的全局`AGENTS.md`仍导致零额外指令检查在模型请求前拒绝测试；尚未验证真实模型回复。原生0.144.4不能在复用原CODEX_HOME认证的同时单独跳过全局说明，接入方式等待用户选择。详见[真实连接核验](../docs/acceptance-codex-real-connection-20261208.md)。

## 连接边界

- 固定监听 `127.0.0.1:11436`，校验准确 Host、Origin。默认网页来源为 `https://yangmingsjtu.github.io`。浏览器 Origin 不包含路径，因此同一 GitHub Pages 账号下的站点共享来源边界；仍需本机一次性配对码和独立 Bearer 能力令牌。
- 仅 `/health` 允许无令牌读取，不含模型、账号、路径或配置。配对码不通过 HTTP 下发，令牌在内存中按浏览器来源保存；网页可主动撤销自己的连接。
- 原 `GET /v1/status` 保持Codex v1兼容；新网页使用 `/v1/runtimes/{runtime}/status`，只返回所选工具版本、模型、提供方名称、会话内配置指纹、验证种类和能否尝试验证。检测成功不代表账号/额度已经验证，后者需要用户点击“测试连接”。
- Codex受控测试使用自己启动的私有 stdio app-server，关闭命令、浏览器、MCP、插件、技能、hooks 等能力；空环境 `environments: []` 移除文件读取/修改工具。调用前核对 app-server 的实际配置和空指令来源，再发送固定文本“只回复连接成功”。不连接已有 daemon、不结束用户的其他 Codex 进程。
- 本机 wire 验证仍见到 Codex 自带 `update_plan` 和 `request_user_input` 两个无文件访问能力的工具；若模型调用工具或要求批准，连接器立即停止自己拥有的进程并保留未知结果，不向用户传递工具内容。
- Codex使用原认证存储和选定提供方环境变量，密钥不进入命令行或返回值。内嵌令牌/自定义请求头、配置 profile、外部指令或模型目录等未支持配置会明确拒绝测试，不降级到宽权限模式。
- 一个进程同时只跑一个测试；固定请求 ID 幂等。90 秒超时不自动重试；取消只说明本机进程已停止，不能确认服务商端是否已处理或计费。只允许返回“连接成功”，不回显任意模型回复或底层异常。
- 个人连接令牌和配置选择留在用户浏览器；连接器自身不保存账户副本或分析缓存。浏览器可能要求允许访问本地网络；连接失败不能证明模型账号有问题。

## 验证

```powershell
npm --prefix ai-connector test
npm --prefix ai-connector run check
$env:LAICAI_CODEX_STARTUP_TEST = '1'
node --test ai-connector/test/startup.test.mjs
$env:LAICAI_CODEX_WIRE_TEST = '1'
node --test ai-connector/test/wire.test.mjs
$env:LAICAI_CONNECTOR_BROWSER_TEST = '1'
node --test ai-connector/test/browser.test.mjs
```

默认测试覆盖 HTTP 能力配对、精确来源/Host、幂等、配置变更、任务隔离、取消、超时、输出限制和配置净化。原生 CLI 验证使用独立空 Codex home、假密钥和只监听本机的假 Responses 服务，不访问真实模型或用户认证，不证明真实账号调用成功。

`wire.test.mjs` 为原生 CLI 验证；`browser.test.mjs` 需要前端已安装 Playwright Chromium，在真实 HTTPS GitHub Pages 页面中向本机连接器配对、读取状态、提交固定测试并撤销连接。浏览器安全保持默认，只授予该来源本地网络访问权限；运行时明确为 TEST 假实现，不调用任何模型。2026-12-08 分别实际通过这两项；上一批常规测试为19项通过、上述两项默认跳过；本轮0.2.0默认44项通过、3项条件跳过，另有两个新工具的原生空HOME认证拒绝验证及实际构建浏览器联验，见[本批验收](../docs/acceptance-multi-runtime-ai-20261208.md)。当前本机检测到 Codex 0.144.4 / openai / gpt-6.1-sol，尚未做真实认证的模型调用。

实现依据为 Codex `rust-v0.144.4` 的 [ThreadStartParams 空环境约定](https://github.com/openai/codex/blob/rust-v0.144.4/codex-rs/app-server-protocol/src/protocol/v2/thread.rs)、[工具环境门控](https://github.com/openai/codex/blob/rust-v0.144.4/codex-rs/core/src/tools/spec_plan.rs)和[配置结构](https://github.com/openai/codex/blob/rust-v0.144.4/codex-rs/core/config.schema.json)。依赖仅 `smol-toml@1.9.1`，已锁定版本和完整性摘要。

## 三工具与配置迁移

连接器启动一次即可选择三种工具，所有测试仍共享一个并发上限。任务ID绑定原工具、会话和配置，切换不能覆盖未决任务；未知结果只核对原请求。未决时可以明确撤销本机授权，成功响应后清除网页会话，但不会据此宣称远端未处理或未计费。

个人配置JSON v2包含`ai.runtime`工具偏好；仍支持v1导入。密钥、配对会话、未决请求和模型配置不在迁移文件里。跨标签或导入的新偏好会等待原未决请求处理完毕后生效，不转交其它运行时。

0.1.0旧连接器仍可连接Codex；Antigravity／Qoder需要将本机源码更新至0.2.0并重启后重新配对。已有Codex v1未决票据继续原路径核对，不自动重发。

Antigravity的官方接入依据与原生未登录验证见[实现说明](../docs/antigravity-runtime-integration-20261208.md)；Qoder见[实现说明](../docs/qoder-runtime-integration-20261208.md)。当前这台机器没有日常安装Antigravity／Qoder，测试下载的官方二进制仅在独立TEST目录，不是用户安装或真实账号验证。
