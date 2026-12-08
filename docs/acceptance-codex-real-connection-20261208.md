# 本机 Codex 与公网页面真实连接核验（2026-12-08）

## 当前结论

真实 GitHub Pages 页面已完成本机连接器检测、一次性配对、原生 Codex 配置读取和测试结果展示。已修复两个真实配置兼容问题。**模型回复验证尚未通过：当前原生 Codex 会加载全局 AGENTS.md，原连接器的零额外指令检查在发送模型请求前拒绝了测试。**

截至本记录的三次页面测试都没有发出 `turn/start`，不能把原生会话建立或界面显示“已连接本机”称为模型调用成功。是否允许沿用原工具的全局指令，等待用户选择；没有修改全局文件、复制认证或临时放开工具能力。

## 已修复问题

1. 默认 `openai` 是原生 0.144.4 的保留供应商 ID，旧连接器给它添加重试设置，导致进程启动即退出。现改用连接器专用的本地注册名，保留原生 `OpenAI` 名称、认证存储、认证对应的默认端点选择、版本及组织/项目头；重试仍为零。注册名不能与原配置碰撞，调用前核对有效模型、路由、认证和传输设置。
2. 原配置中的 `hooks.state` 是启用/信任状态元数据，旧检查误要求它也是空命令数组。现按固定版本的类型检查十种空事件数组及状态字段；未知字段、非空处理器以及 `features.hooks=true` 仍然拒绝。

没有修改用户的 Codex/cc-switch 配置、模型选择或账号，没有改动行情服务、五分钟采集和数据库。

## 公网与原生证据

页面：<https://yangmingsjtu.github.io/laicai/>。使用真实公网 HTML/JS/CSS 和正常 Chromium 安全设置，单独授予该 HTTPS 来源本地网络权限；无请求替换、假模型或行情夹具。浏览器配置独立于用户的日常浏览器。

页面实际操作为“AI 连接 → 检测本机连接器 → 输入一次性码 → 连接 Codex → 发送测试消息”。读取到 Codex `0.144.4`、配置供应商 `openai`、配置模型 `gpt-6.1-sol`。这三个值不证明上游已经处理模型请求。

| 原始运行目录（`artifacts/` 下） | 原生结果 | 原测试结果 |
| --- | --- | --- |
| `codex-real-public-20261208-7a90b803-5811-4cf2-8089-80ac2db5bbd7` | 保留 ID 覆盖被拒，退出 1，没有初始化回执 | failed / CODEX_ISOLATION_REJECTED |
| `codex-real-public-20261208-eb41ae3a-2c51-4376-a769-586267ea4f20` | 初始化与 config/read 成功，hooks 元数据检查拒绝，正常退出 0 | failed / CODEX_ISOLATION_REJECTED |
| `codex-real-public-20261208-6c67d44d-0dd6-4064-8688-6724946c752f` | config/read 与 thread/start 成功，额外指令来源检查拒绝，正常退出 0 | failed / CODEX_ISOLATION_REJECTED |

每次保存独立原始运行脚本、实际响应体及摘要、页面截图、原请求 ID、原生进程 PID/退出和允许列表内的协议元数据。配对响应实际收到并计算摘要，但含临时能力令牌的正文不落盘。没有保存原生诊断、认证、配置正文或任意模型文本。第二、三次另有实际 stdin 方法记录，均无 `turn/start`。

实际读取的三个入口静态文件与已发布构建一致：`index.html`、`assets/index-aSVLEebz.js`、`assets/index-3SnUQXu9.css`。这不是重新发布，也不是其它网络/设备的可达性证明。测试浏览器和测试连接器均已关闭，配对会话随之撤销；没有留下常驻连接器。

## 回归与剩余工作

- 完整连接器测试：48 通过，4 条原生/浏览器测试默认显式跳过。
- `LAICAI_CODEX_STARTUP_TEST=1`：固定版本原生启动 1 通过，空 TEST home、继承 hook 状态及开启的 hook 初始配置、实际 initialize/config/read、有效隔离检查和正常退出；无模型请求。
- 原生假 Responses wire：1 通过，使用独立 TEST home 和假密钥，不能代表真实账户成功。
- 语法、`git diff --check` 通过。
- 待完成：用户选定全局指令处理方式后的真实模型返回、刷新恢复配对且不重复调用、主动撤销授权。原失败记录保持失败，不由后续通过覆盖。

原生启动回归运行方式：

```powershell
$env:LAICAI_CODEX_STARTUP_TEST = '1'
node --test ai-connector/test/startup.test.mjs
```

`project_doc_max_bytes=0` 仅限制项目说明；原生 app-server 独立读取原 CODEX_HOME 的全局说明。原认证仍使用该 home，因此不能用更换 home 的方式无感绕过。具体股票 AI 分析、其它两个工具的真实账号、多日稳定性均不在本次验证范围。

固定版本依据：[供应商与默认端点](https://github.com/openai/codex/blob/rust-v0.144.4/codex-rs/model-provider-info/src/lib.rs)、[认证管理器](https://github.com/openai/codex/blob/rust-v0.144.4/codex-rs/model-provider/src/auth.rs)、[hook 类型](https://github.com/openai/codex/blob/rust-v0.144.4/codex-rs/config/src/hook_config.rs)、[全局指令加载器](https://github.com/openai/codex/blob/rust-v0.144.4/codex-rs/codex-home/src/instructions/mod.rs)。
