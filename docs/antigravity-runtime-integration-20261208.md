# Antigravity 本机接入（2026-12-08）

本批使用未修改的官方 `agy acp`，复用打开网页的电脑上的 Antigravity 登录。它是运行时接入，不是把 OAuth 凭据提取为共享模型 API。Google 官方允许通过支持的 ACP／headless 接口包装原运行时，并禁止把个人权益池化为多人共享原始模型代理。[官方 ACP](https://antigravity.google/docs/ide/extensions/acp/)、[官方 FAQ](https://antigravity.google/docs/faq/)、[条款](https://antigravity.google/terms/)。

## 能力与使用

1. 用户在自己的电脑安装官方 Antigravity CLI，并在原生 `agy` 中登录一次。Windows 默认可执行文件是 `%LOCALAPPDATA%/agy/bin/agy.exe`；也支持 PATH 或连接器 `--antigravity-path` 显式原生绝对路径。
2. 网页与本机连接器配对，选择 Antigravity 并检测。
3. 点击验证接入后，连接器只进行 ACP 初始化、创建空会话和关闭会话，不提交模型提示词。成功仅表明原生协议与会话可以建立，不证明模型回复、账号剩余额度或股票分析可用。

当前准入版本为 **1.5.26**。程序检查 `--version` 和 `acp --help` 的实际能力；未经核验的其他版本明确不可测试，不自动更新 CLI。官方网站支持 Windows 原生 CLI；常规安装使用[官方下载页](https://antigravity.google/download/)。

## 实现边界

新适配器位于 `ai-connector/src/antigravity-runtime.mjs` 与 `antigravity-runner.mjs`。使用同一连接器配对、精确来源、请求幂等与原任务身份，状态有 `test_kind: connection`。版本、原生文件身份、实际设置和允许的环境在当前进程中形成带随机盐的指纹，不返回路径或认证内容。

每次只启动自己拥有的 stdio 子进程，使用新的私有空工作目录；客户端不提供文件读写或终端能力，MCP列表为空。仅发送 `initialize`、`session/new`、`session/close`，拒绝服务端工具／权限请求、模型输出及其他未知消息。保留少量 ACP 会话元数据通知的结构准入，内容丢弃。90秒期限、128KiB输出上限和原未知／取消结果语义不变。

实际原生帮助确认支持 `--include-default-customizations=false`，测试同时传该开关与关闭遥测、私有日志路径。全局扩展目录、规则、skills、启动脚本或不支持的设置存在时拒绝；不修改或删除用户文件来绕过限制。官方文档说明默认权限可包含自动工具执行，所以本批不把 headless 默认模式或一句“不要使用工具”当作工具隔离。[原生权限说明](https://antigravity.google/docs/cli/headless/)、[扩展发现目录](https://antigravity.google/docs/customization-discovery/)。

连接器不读 OAuth／keyring／token 文件。认证交由原生 CLI；原生 CLI 自己可能正常维护设置和会话数据。Google SDK 的公开认证路径是 API key、ADC 或本地推理，未列出复用 CLI 的个人 OAuth，因此没有把 SDK 冒充成个人登录的替代方式。[SDK 认证](https://antigravity.google/docs/sdk/authentication/)、[原生设置生命周期](https://antigravity.google/docs/settings/?tab=cli)。

## 实际验证

- 9项默认适配器回归通过：原生位置与拒绝包装脚本、设置和环境净化、opaque指纹与变更、缺失安装、协议成功及关闭、未认证静态错误、拒绝工具／模型消息、输出上限、取消和超时。
- 官方 PowerShell 安装脚本只读取，未执行安装。使用该脚本指定的官方 updater manifest 下载 Windows x64 **1.5.26** 原生文件至独立 `.local/antigravity-native-TEST-c707213ba70842e691221bc57e9722a1/`，SHA512与manifest一致。原件282,555,672字节，SHA512为 `9cfbf2253b0f7dd4d9bf8b9e8cef9f7d3b62726a567bc7af151baa85616130b8c8673dbe8a3e45119eecd69978ba2ef98a4bec84d1286b088b9ac3f72cc99745`；未加入PATH或安装到用户目录。
- 独立空HOME实际 `--version`、`acp --help` 退出0；正常 stdio 初始化返回 ACP1 / Antigravity ACP Server / 1.5.26。无凭据的 `session/new` 返回 `-32000 Authentication required`，stdin关闭后原生进程自然退出0。没有提交任何模型请求，也没有认证或复制用户账户。
- 新 `antigravity-native.test.mjs` 在相同官方原生文件、另一个新私有空HOME上通过1项实际适配器测试，确认映射为 `ANTIGRAVITY_AUTH_REQUIRED`。默认跳过，显式运行可设置 `LAICAI_ANTIGRAVITY_NATIVE` 为官方原生文件绝对路径。

当前这台电脑的日常环境没有检测到 `agy`；原生正向已登录会话和真实模型响应尚未验证。假进程协议成功用来验证适配器状态机，不等同于真实账号成功，也不补证模型付费额度。
