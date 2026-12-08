# Docker Desktop 本机恢复与复发限制

2026-10-02，经用户授权，仅对本机通信端点做可回滚处理；不恢复出厂、不删除镜像或数据库。隔离异常端点后，Docker Desktop 4.85.0 的 Linux 引擎 29.6.2 成功启动并运行测试容器；但一次正常重启复现故障，因此这是运行恢复措施，不是根因修复。

## 现场证据

启动首先在 `Docker/run/dockerInference` 失败，清除该启动障碍后又在 `docker-secrets-engine/engine.sock` 失败。Windows 报无法访问文件；这些对象均为零字节 `ReparsePoint`（重解析点），原始修改日期为 08-04。单独重命名端点也失败，两个父目录自身则是普通目录。

仅确认“端点残留阻止启动”，没有证明是什么系统组件造成无法删除。[Docker 项目问题 625](https://github.com/docker/desktop-feedback/issues/625) 和[问题 460](https://github.com/docker/desktop-feedback/issues/460)包含同类报告；这些报告不是官方修复承诺，也不能替代本机证据。

## 实际操作与保留路径

每次均先确认 Docker Desktop 与后台进程已退出，验证解析后的绝对路径仍在指定父目录内，并确认目录只含预期零字节通信端点，再整体改名、新建原名空目录。没有执行递归删除、清理卷、修改全局配置或 Windows 注册表。

以下路径均相对 `C:/Users/40144/AppData/Local/`，保持在原磁盘：

| 保留目录 | 内容及原因 |
| --- | --- |
| `Docker/run.stale-20261002` | 最初的三个旧端点：`dockerInference`、`dockerEthernetVfkit`、`userAnalyticsOtlpHttp.sock` |
| `docker-secrets-engine.stale-20261002` | 最初唯一的旧 `engine.sock`；目录没有凭据数据库或配置文件 |
| `Docker/run.attempt-20261002-154528` | 首次尝试因另一端点失败后新留下的 `dockerInference` |
| `Docker/run.restart-failed-20261002` | 成功启动后，正常重启失败留下的三个端点 |
| `docker-secrets-engine.restart-failed-20261002` | 同次重启留下的 `engine.sock` |

原始文件均保留。Docker 的 `wsl/disk/docker_data.vhdx` 与 `wsl/main/ext4.vhdx` 没有删除、改名或重建；引擎启动会正常写入它们，所以不能声称虚拟磁盘字节未变。

## 验证及边界

- `docker version` 返回服务端 29.6.2，`docker info` 返回 Linux / overlayfs。恢复后列出 5 个现有镜像、0 个容器、0 个卷；没有启动已有应用。
- 使用已经存在的 `hello-world@sha256:c3cbe1cc1aa588a64951ac6286e0df7b27fe2e6324b1001c619bb358770c0178`，指定 `--pull=never --network none --read-only --cap-drop ALL --pids-limit 32`，在重启前及再次恢复后各执行成功一次。仅这两次无挂载、无网络的临时测试容器通过 `--rm` 自动清理；最终仍为 5 个镜像、0 个容器、0 个卷，未删除任何镜像、卷或业务数据。其固定欢迎文案提及拉取镜像，不代表本次发生拉取。
- `docker desktop restart --timeout 45` 未通过，再次出现端点不可访问；命令以超时错误退出。已保留该轮端点并重新启动，不把第一次启动成功写成“重启问题已解决”。
- 日常接口 8000、前端代理 5173、只读验收 8023 的就绪检查均返回 200。没有启动本项目 Worker（后台任务进程）或旧 8022。

本恢复阶段只证明 Docker 引擎当时可运行，不证明应用迁移或业务链路。随后另用全新测试卷和 8024 完成了[项目容器基线验收](acceptance-container-baseline.md)。旧多版本服务已经退役，其资料另行本机归档，当前边界见[单版本清理说明](single-version-cleanup.md)。运行 Compose 前应确认端口、数据库和后台配置，避免与日常服务冲突。宿主重启复发仍未根治。

## 回滚与再次发生时

回滚只撤销目录改名，不保证 Docker 可用：先正常退出 Docker 并确认相关进程停止；分别把当前 `Docker/run`、`docker-secrets-engine` 改名另存，再把上述两个最初的 `.stale-20261002` 目录恢复原名。不得覆盖或删除新目录；其余尝试记录保留。

若再次启动失败，先检查具体日志与目录内容，不能套用通配符批量清理。只有目录仍只包含已知零字节端点、且没有活跃进程时，才可按本次边界另名保留再建空目录。发现新增文件、真实凭据、路径跳转或运行中的容器时停止处理。未安装自动修复、登录启动或周期清理任务；升级、驱动或其他系统级修复另行评估。
