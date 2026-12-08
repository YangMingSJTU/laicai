# Qoder 本机接入验证（2026-12-08）

本批仅提供接入能力：网页经本机连接器检查 Qoder 原生 ACP 连接和现有登录状态，不发送分析材料或模型提示词。`test_kind` 固定为 `connection`，不能把连接成功解释为模型输出、额度或股票分析已经验证。

## 官方接口与取舍

- [Qoder ACP 文档](https://docs.qoder.com/cli/acp)提供原生 `qoder --acp` 标准输入输出协议；登录沿用本机 Qoder CLI，用户先在终端完成 `qoder login`。
- [CLI 参数文档](https://docs.qoder.com/cli/cli-reference)提供空工具列表、严格 MCP 配置、配置来源选择、无会话持久化和显式配置目录。首版适配已核实的原生 CLI `1.1.107`；其他版本返回明确的版本不支持状态，避免未经核验地继续。
- [SDK 认证文档](https://docs.qoder.com/cli/sdk/authentication)也提供复用本机 CLI 登录的方式。本批直接使用官方 ACP，无需新增 SDK 或接管登录令牌。
- [安装文档](https://docs.qoder.com/cli/installation)提供原生安装方式。本批实测 Windows x64 官方二进制；未验证其他平台的真实启动。
- [配置文档](https://docs.qoder.com/cli/settings-reference)用于核对关闭 Hooks、技能、工作流、自动更新和遥测的设置。本批不支持把任意配置透传成执行参数，也不读取、复制或导出认证文件。

## 执行边界

1. 只定位原生可执行文件，Windows 不执行 `.cmd` 或任意 Shell 包装器。检查版本和帮助文本；本机未安装时返回 `QODER_NOT_FOUND`。
2. 读取最多 1 MiB 的 `settings.json`，仅提取有界模型名称用于显示和选择，其余内容只参与 HMAC 配置指纹，不传给网页。二进制内容 SHA、路径、版本、配置原文、选中模型、配置目录和白名单环境共同绑定 `config_revision`；启动前重新检查。
3. 使用新建且核验身份的私有临时工作目录，设置 `--setting-sources ''`、`--tools ''`、`--disallowed-tools '*'`、空 MCP 加 `--strict-mcp-config`、关闭全部 Hooks 和内建技能；不继承任意 Node 注入、SDK 认证负载、PAT 或工作流环境变量。认证由原生运行时访问原配置目录完成。
4. 固定协议顺序为 `initialize` → `session/new` → `session/close`。不提供文件或终端能力，不发送 `session/prompt`、`authenticate`、历史恢复或工具响应。只丢弃少量明确定义的会话元数据通知，其他请求和模型输出一律拒绝。
5. `initialize` 在未登录时也会成功，所以它不能单独产生“连接成功”。只有当前原生 `session/new` 返回受认证保护的新会话，且该会话关闭回执收到后，才进入成功候选状态。
6. 共享 90 秒上限和 128 KiB 输出上限，取消只操作持有的本次子进程。Qoder 1.1.107 ACP 在标准输入 EOF 后可能继续驻留；本连接收到会话关闭回执后停止其拥有的进程，等待原始 `close` 事件并核验自有目录清理后才回成功。这是明确的本机终止，不宣称原生优雅退出。未知协议、超时或清理失败不会成为成功。

`context.fileName: []` 在当前公开实现中会回退为 `AGENTS.md`，因此未将其作为关闭指令的依据。生产适配器既不发送模型提示，也不使用测试用伪响应参数。

## 实际验证

官方安装脚本和发行 manifest 均只读获取，没有全局安装或修改用户配置。新建的 `.local/qoder-native-TEST-*` 目录保存下载和测试材料，未纳入 Git：

- 官方安装脚本：<https://qoder.com/install.ps1>
- 发行清单：<https://qoder-ide.oss-accelerate.aliyuncs.com/qodercli/channels/1.1.107/manifest.json>
- Windows x64 压缩包 SHA-256：`57b6eaff23f95d8f47c36c43a0f6e926a9915c71ab96ccf80d8abe638ab47933`
- 解压出的 `qodercli.exe` SHA-256：`f4820acf4c6923dbeec0655f552b251e70455b3da2a6cf828be734ed574c4998`

原生 `--version` 返回 `1.1.107`，`--help` 检查通过。新 TEST home 的 `initialize` 返回协议版本 1、`qoder-cli` 身份、`qodercli-login` 认证方式和会话关闭能力；随后 `session/new` 返回 `-32000` 与 `Authentication required: Authentication is required.`。最终适配器准确返回 `failed / QODER_AUTH_REQUIRED`，没有模型调用、网页登录或用户认证数据复制。原始子进程关闭后另行查询未发现 `qodercli.exe` 仍在运行。

配置原文不变时 `verify()` 为真；只修改 TEST 设置后为假，重新检查产生不同 revision。该实测仅证明配置变化确实使旧计划失效，未修改用户设置。

保留早期失败与后续修复分别记录：第一次单独 initialize 的探针超时；随后有界探针获得原生回执并终止原进程。精确认证错误格式的首次检查被保守归为 `QODER_CONNECTION_FAILED`，补充原生错误前缀回归后，独立重跑返回 `QODER_AUTH_REQUIRED`。后一次通过不替换前一次记录。

自动化检查命令：`node --test ai-connector/test/qoder*.test.mjs`。当前 12 项通过，覆盖完整协议、必须通过会话鉴权、关闭回执与原进程 close、精确错误映射、工具/模型通知拒绝、配置变更、输出上限、超时、取消、参数隔离与环境白名单。

成功会话的协议顺序由受控假子进程单元测试覆盖；真实已登录账号的成功会话、模型调用、额度和股票分析均未验证。本机此前没有可用 Qoder CLI，因此不把测试下载误报为已给用户安装或已连接。

## 稳定错误代码

发现阶段：`QODER_NOT_FOUND`、`QODER_NATIVE_REQUIRED`、`QODER_VERSION_UNSUPPORTED`、`QODER_CAPABILITY_UNSUPPORTED`、`QODER_CONFIG_UNSUPPORTED`、`QODER_CONFIG_CHANGED`、`QODER_DETECTION_FAILED`。

连接阶段：`QODER_AUTH_REQUIRED`、`QODER_CONNECTION_UNAVAILABLE`、`QODER_CONNECTION_FAILED`、`QODER_PROTOCOL_REJECTED`、`QODER_CLEANUP_UNCONFIRMED`、`CONFIGURATION_CHANGED`、`TEST_TIMEOUT`、`TEST_OUTCOME_UNKNOWN`、`LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED`。网页只接收这些静态代码，不接收原始 stderr、路径、配置或认证错误详情。
