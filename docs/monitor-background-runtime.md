# 本机五分钟监控后台

采用一个当前用户后台任务，运行专用 PostgreSQL、本机完整页面和独立公网只读 API。网页关闭后进程仍可采集和保存；采集器只有一个。行情来源未配置时保持未配置状态，不生成价格或提示。

2026-12-07 当前 profile 为 `C:/Users/40144/AppData/Local/LaicaiMonitor/96b19e2b12a8405d8343b17081e07a40`，已同库切换守护修订 `71bebbfbf05c420088fff1bca511b18c`。新任务名为 `LaicaiMonitorWatchdog_96b19e2b12a8405d8343b17081e07a40_71bebbfbf05c420088fff1bca511b18c`，旧正常任务已精确移除，原 30 条报价与数据库身份保持。用户已授权腾讯主源、efinance 显式可选，来源仍五分钟采集；状态证据每分钟只读观察。公开应用未配置来源／数据库。旧 `1ccd…` unknown／锁保留，未放宽退役 guard。见[同库恢复验收](acceptance-monitor-automatic-recovery-20261207.md)及[早先行情记录](acceptance-tencent-main-monitor-20261207.md)。

同日独立 TEST 已完成三次自然采集、真实上穿触发买／卖候选与原期限到期，三阶段四宽及原正常停止通过。测试条件没有写入正式库；正式首页可添加用户自己的价格条件。实际下穿、自然断流及多日仍未由此次有限链覆盖。

此方案使用 Windows 任务计划程序的登录触发器及每分钟自然检查，运行中 IgnoreNew；进程独立于 Codex 执行会话；需要这台电脑开机、用户已登录、网络正常。尚不覆盖注销后运行、休眠唤醒、断电恢复或多日稳定，不修改全局电源设置。浏览器通知仍要求页面打开。

## 数据与公开边界

初始化只创建新的专用 cluster 和数据库，不接管、升级或停止旧日常服务。私有根目录在 `%LOCALAPPDATA%/LaicaiMonitor/<profile_id>`，限定当前用户和 SYSTEM 访问；数据库凭据由当前用户 DPAPI 加密，不进入命令行、前端或文档。

| 端口 | 绑定与用途 |
| --- | --- |
| 15434 | `127.0.0.1`，新监控专用 PostgreSQL |
| 8062 | `127.0.0.1`，本机页面及规则编辑 |
| 8060 | `127.0.0.1`，Funnel 对应的只读 API |
| 8063 | `127.0.0.1`，独立行情中继，仅本机采集器按需读取 |

同一监督进程承载两套独立应用和监听端口，不提供 OS 进程级隔离。本机应用连接专用数据库；公开应用未配置数据库或来源，明确显示未配置，不转发到本机完整 API。未来展示真实数据需要另行核实匿名公开展示范围，再配置专用读取路径；本机用途许可不能自动扩展成公开展示许可。

腾讯在仅含标准库的隔离环境运行；efinance 可选环境另含固定 SDK。两者均是受管理子进程，具有原生身份及独立 STOP 票据，没有生产第二轮询器或自动兜底。profile/v2 绑定解释器环境文件清单与脚本，正常停止须确认中继及其 launcher 排空、原退出和端口释放。中继 ready 不代表行情成功。

新部署按当前选择先准备腾讯环境，不安装 SDK：

```powershell
& backend/.venv/Scripts/python.exe -m venv --without-pip D:/absolute/new-tencent/venv
& backend/.venv/Scripts/python.exe scripts/prepare_efinance_monitor_relay.py `
  --run --provider tencent --python D:/absolute/new-tencent/venv/Scripts/python.exe
```

脚本名为兼容保留，实际来源由封存的 `provider` 决定。用它返回的新私有 `relay-config.json`，在下面准备命令加上 `--relay-config <该文件>`。选择 efinance 时显式用 `--provider efinance` 和独立已安装 0.5.9 的 SDK 环境，不能修改已运行 profile 或同时启动第二个生产来源，详见[接入说明](efinance-local-monitor.md)。

## 当前新版管理

当前后台已启动，不要再运行下面的旧版安装或前台启动命令。新任务使用原私有部署修订；源码变化会拒绝当前修订启动，不通过删锁或改 profile 处理。恢复机制和未知边界见[异常恢复说明](monitor-automatic-recovery.md)。

```powershell
$monitorProfile = 'C:/Users/40144/AppData/Local/LaicaiMonitor/96b19e2b12a8405d8343b17081e07a40'
$monitorDeployment = '71bebbfbf05c420088fff1bca511b18c'
pwsh -NoProfile -File scripts/monitor-watchdog-task.ps1 `
  -Root $monitorProfile -Deployment $monitorDeployment -Operation status
```

正常停止与多日报告：

```powershell
& backend/.venv/Scripts/python.exe -I -B -m laicai.market.monitor_runtime `
  stop --root $monitorProfile
& backend/.venv/Scripts/python.exe -I -B -m laicai.market.monitor_supervisor `
  stability-report --root $monitorProfile --deployment $monitorDeployment
```

正常停止会持久保存 stopped，后续自然周期和下次登录不会复活业务进程。需要恢复运行时，显式执行下面的 resume；已安装的 watchdog 会在后续自然周期检查该意图，无需手动 Task.Run。来源仍需每代至少 300 秒冷却，不承诺精确恢复 SLA。

```powershell
& backend/.venv/Scripts/python.exe -I -B -m laicai.market.monitor_supervisor `
  resume --root $monitorProfile --deployment $monitorDeployment
```

## 旧版初始化与操作留档

以下用于原 v1/v2 或新目录的历史流程，不用于当前 `71bebb…` 修订。已确认归属的新版异常代会在同库恢复；旧版 unknown 仍需原保守检查，不能照新版规则接管。

### 首次准备

使用已通过验证、独立目录中的普通前端构建。以下命令创建全新目录；不接受已有数据库 URL，也不覆盖原 profile。

```powershell
& backend/.venv/Scripts/python.exe scripts/prepare_monitor_runtime_store.py `
  --run --static-dir D:/absolute/path/to/normal-build
```

新目录记录 bootstrap、数据库名／OID／所有者／系统标识和迁移结果；初始化后先正常停止 PostgreSQL。profile 绑定源码、构建资产、可执行文件与 PostgreSQL 配置；这些内容变化会拒绝启动，需要独立检查和更新流程，不能通过删除锁或票据重试未知实例。

## 安装、启动和查看

将 `$monitorProfile` 设为本次准备命令实际返回的根目录。使用 PowerShell 7，不需要管理员权限或产品登录。

```powershell
$monitorProfile = 'C:/Users/40144/AppData/Local/LaicaiMonitor/<实际profile_id>'
pwsh -File scripts/monitor-task.ps1 -Root $monitorProfile -Operation install
pwsh -File scripts/monitor-task.ps1 -Root $monitorProfile -Operation run
pwsh -File scripts/monitor-task.ps1 -Root $monitorProfile -Operation inspect
```

任务名为 `LaicaiMonitor_<profile_id>`，仅创建新任务，使用当前用户交互令牌和最低权限。手动运行后须检查该 profile 下原 `ready.json`、本机实际 HTTP 和对应监听身份；任务的 Running 状态本身不是服务就绪证明。手动运行测试也不是实际重新登录或重启测试。

## 正常停止

```powershell
& backend/.venv/Scripts/python.exe -I -B -m laicai.market.monitor_runtime `
  stop --root $monitorProfile
```

停止只依据该次原始私有启动票据和持有的原生进程身份，不从当前端口猜测实例。两套 HTTP 服务排空后关闭连接池，再对原 PostgreSQL 发起正常 smart stop；等待原 host、venv launcher 和 PostgreSQL 原生退出以及端口释放后，才写完成证明。没有强杀兜底，不用任务计划程序的“结束”代替这个命令。

若结果未知，保留原始 `STOP`、日志、锁和数据库，先检查原实例；不能把后一次成功重标为前一次成功。需要取消登录启动时，先确认原实例已正常停止，再执行：

```powershell
pwsh -File scripts/monitor-task.ps1 -Root $monitorProfile -Operation remove
```

该命令只移除 XML 与原 profile 精确匹配的空闲任务，不删除数据库、证据或其它任务。停止后台会让公网页面显示连接不可用；GitHub Pages 静态页面仍保留。

## 异常退出后的检查

```powershell
& backend/.venv/Scripts/python.exe -I -B -m laicai.market.monitor_runtime `
  diagnose --root $monitorProfile
```

该命令只检查原控制、原生身份和本地监听；不解密、连接 PG 或读行情。`running` 不证明来源健康，`orphaned` 不代表原运行正常退出，`unconfirmed` 不允许修复。不要删除 active／running.lock 或用原目录重新启动。

已确认全部原进程消失、原四端口空闲且任务没有实例时，可仅禁用该旧任务：

```powershell
pwsh -NoProfile -File scripts/monitor-task.ps1 -Root $monitorProfile -Operation retire
```

`retire` 保留原数据、锁、未知结果及前后 XML，只核验 Enabled 变化。之后用新的私有目录准备全新专用库／profile；不自动恢复旧数据。新旧任务不能共占端口，TEST 中继占用也会拒绝退休。这是保守的人工恢复流程，不代表已经实现异常退出后的全自动恢复或多日稳定。
