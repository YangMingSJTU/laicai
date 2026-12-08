# 本机监控异常恢复验收（2026-12-07）

范围为用户明确授权的本机腾讯主源、五分钟采集及同库异常恢复。公网不接数据库或行情，不新增产品登录、研究或交易权限。实现说明见[异常恢复](monitor-automatic-recovery.md)。本文件区分冷恢复、真实行情、非空历史和多日观察，不以局部结果代替整体通过。

## 实现与边界

新增显式部署修订、跨会话的单目录租约、每代原子创建的私有 Windows Job、原进程身份及可选配对 WMI 观察。只有已实际退出的原采集主进程允许对自己的 Job 做异常收束；来源失败、损坏的控制、超时和未知句柄关闭没有强杀权限。普通受控错误保留 Job、租约与原句柄，诊断写失败也不能变成退出／杀进程的理由。

恢复仅归档已经确认消失的一代运行标记。原 PostgreSQL PID 文件必须与 ready 时持原生句柄保存的完整文件 hash 一致，所有路径限制在原根目录内；原数据库六字段身份、原 data_dir 和 bootstrap 均保持。没有原 ready 的部分启动及旧版未知实例保持阻塞，不能猜 PID 或删锁。

重启撤下当前报价有效性、清空规则比较基线，报价／候选历史、命令和规则版本保持。持久来源预算每代至少等待 300 秒，不用重启清除拒绝或限流；未完成的来源请求保持未知。首次从 v2 切换另外核验原正常停止后的最后来源摘要。后台只读观察最终采用 60 秒，来源采集仍为 300 秒；避免观察与来源采集固定同相位而一直读到旧快照。

## 单元及 Windows 边界

- 原运行控制、部署修订和 Windows 原生工具组合：245 项通过。
- intraday 六文件：155 项通过；原 300 秒采集、180 秒新鲜与候选期限保持。
- 来源中继与真实行情 driver：223 项通过／2 项明确 opt-in 跳过；另有原实际样本离线重放通过，不能计为本轮新的行情请求。
- 新任务脚本最终 49 项纯边界通过；实际链见下节。

最终恢复／观察器 80 项通过，冷恢复 runner 53 项通过，原 Task 工具 27 项通过。未运行完整后端或前端全量回归；本轮没有前端源文件修改。

## 真实 Task 有限链

原独立 TEST `dd3d0d4cc6ec410491de612203aac159`、修订 `f222992facab4b958ce5c0cf2fb01d8f` 用于注册、状态读取、没有 resume 时的 Task.Run、精确删除及任务不存在复核。最后六阶段全为实际进程退出 0，Task LastTaskResult 为 0，hidden instances 为零；desired、业务运行标记、PG 及来源预算始终未创建。原 XML 和 base/bootstrap/secret/deployment seals 保持，删除期间持有原目录租约。

原件：`.local/monitor-supervisor-task-test-20261207/963fe083ec724b2089a1c4da3ea83281/`。最初 driver codec 错误和 PS 七位时间被错误交给六位校验的两次 unknown 分别保留；修复只作用于 Task 回执的局部时间校验，不改金融／来源时钟合同或原字节。这是按需 Task.Run，不是实际重新登录或异常任务重试；任务自身 stdout 未采集，不以 LastTaskResult 冒充 stdout 证明。

## 冷恢复前代与原失败

首次冷链 `dd3d…/recovery-acceptance/7cc544e8b61a4c30a9ccf71e306e54a9/` 实收主进程退出 86 及守护进程退出 87，但 driver 错把交接中的已知旧 active 指针当成外来父进程，整体原退出 2／unknown 保留。随后新守护进程的独立合作停止和七原生退出 0 另存 `.local/monitor-recovery-separate-stop-20261207/6e7375123a094567b0b997c5406398a0/`，不改标原失败。

修正 driver 后，新 TEST `5b0dfd1c4f094f5095936ae70c92bd0a`／修订 `aa091b81d3bb4455b934d698a905d43f` 完成完整冷链，原 runner 30680 与原外层 session50241 均实际退出 0：主进程 86 → 新代；守护进程 87 → 按原票据启动新守护进程；正常停止 → 持久 stopped 不复活；显式 resume → 再次正常停止。

该前代采用旧 300 秒观察接线，原件保留于 `.local/monitor-recovery-runner-launch-20261207/c8b77532543f4d069e0d806e088561a7/` 与 `5b0d…/recovery-acceptance/62c0c7cdd6614c5489e7f3dae0bc4778/`，不改称最终 60 秒版本。

必须区分退出值与正常收尾：主进程故障时原 host／launcher 为 86，PG 为 `3763093833`、relay 两者为 3；守护进程故障时原 supervisor／launcher 为 87，Windows Job 关闭后的五个子进程实际退出值可以为 0。后者没有原 STOP/result/completed，仍为异常未知，不能称 graceful。只有两次真正正常停止具备完整排空票据及七个原生退出 0。

## 正式切换前独立基线

`artifacts/monitor-rollout-independent-baseline-20261207-5ede40b5/` 保存原正式 `96b19…/ebb919…` 的五原生身份、四监听、RR/read-only 六字段数据库身份及五表计数 `quotes=30, rules=0, events=0, commands=0, runtime=1`。本机报价在午休显示不可用及原 `CLOCK_INVALID`，旧价格均为空；午休也经过此保守校验分支，不能据该错误码推定电脑又走时不准。

正常配置代理路径的实际公网 HTTPS 六项边界通过，应用仍是闭合未配置空态；直接 DNS／固定公网地址探测超时保留 unknown。没有绕代理设置或把代理路径称为强制公网直连证明。旧 `1ccd…` 的原未知进程、数据及锁保持，不放宽退役 guard。

## 最终 60 秒观察版冷恢复

最终 TEST `f97e1dd12b6f45df8a5420a8ff5cdca8`／修订 `65d04b9261174cd7887d6f310fd86c00` 再次完成四代冷链，原 runner 与外层 session71139 实际退出 0。原件为 `.local/monitor-recovery-final-runner-20261207/cd08fc5cfdc04a66beea2e4bffe4a0ec/` 与 TEST 下 `recovery-acceptance/c17c65fe52604073918e6b8b950c9eb2/`。

四份实际 runtime 正文均匹配最终源码 `c27df349…`；四代持久预算均有真实 activation、首请求至少等待 300 秒且实测上游请求为零。原 79 表仅 runtime 变化，15 序列保持；原 PG PID hash 归档与 unknown、两次正常停止和 stopped probe 均闭合。观察器策略实际为 60 秒，四次首读原件无 admission violation；此链没有同代自然一分钟重复或真实行情、非空规则证据。

## 正式同库切换与独立复核

12:18 起正式 profile `96b19e2b12a8405d8343b17081e07a40` 使用修订 `71bebbfbf05c420088fff1bca511b18c`，部署 seal 为 `af0fba030037dc37182737b5f96e68ad01c6132e333f0110eb6bed6874347a7d`。原五个进程合作退出 0，旧任务按原 XML 精确移除；新任务注册、状态、resume、COM Run 与最终状态均原退出 0。此前仅准备的 `14496…` 修订未使用，保留原件。

新监督运行 `32f83a24baf948bda185918d020de050`、采集运行 `38eb87390a6447fa9f98c67ab9d01d51`，任务为 `LaicaiMonitorSupervisor_96b19e2b12a8405d8343b17081e07a40_71bebbfbf05c420088fff1bca511b18c`。原 profile/bootstrap/secret/data_dir 均保持，六字段数据库身份仍为原 `laicai_monitor_20261207`。79 表仅 runtime 变化，15 序列保持；30 条原报价和零规则／零命令／零候选保留，不冒称非空用户规则恢复。

正式切换原件：`.local/monitor-production-rollout-20261207/393f4fb0b5bc4977968e8ec0777528e1/2ffb8b3a83ab4e85bbd1003d35fda592/`，包含原正文、命令退出和 `collected-terminal.json`；原父启动器实际退出 0、原生关闭确认。外部 any-Job 观察与内部私有 Job ready 证据明确分开，不混称同一个句柄的外部查询。

Root 独立复核保存在 `artifacts/monitor-recovery-independent-current-20261207-7414e7ce/`：七个原生身份持续 live，原审计句柄关闭，实际 runtime 匹配最终源码、只读数据库身份保持；页面周期 60 秒、采集周期 300 秒，正式规则／提醒均为零。公开实际 GET 仍 unconfigured，配置数据库／来源为空。观察器已有两次真实只读观察，无 violation，报告保持 pending／未满三个实际来源日期。此时仍在首代来源冷却和午休，不声称新鲜报价成功。

## 待补的独立结果

实际 Task 失败自动重试、实际下穿、非空真实历史恢复及三个实际来源日期的上午／下午观察，分别记录结果后才可确认。整机重启、真实登录触发、注销后运行、持久校时和多日稳定均不能由冷进程故障或一次 Task.Run 代替。

独立 TEST 后续发现：原 `PT1M/5次 RestartOnFailure` 在这台机器上未观察到自动恢复。原 supervisor／launcher 已实际退出 87，等待 130 秒仍无新代，Task 为 Ready／LastTaskResult87；原 XML 与 desired 在故障后没有改成 running，也没有手动 Run 补结果。原件 `.local/monitor-task-retry-test-20261207/3f93d21a52ac4f58a3b8c6fe92bf8ff6/` 保持 pending；故障代、锁和 unknown 保留，收尾仅将 desired 设为 stopped，确认四端口释放。前一 hidden-instance 观测器失败及其独立正常停止另存，不改标。

因此，仅注册 RestartOnFailure 不计为本机自动恢复证明。另行验证独立每分钟重复触发的 watchdog 任务，保持 IgnoreNew、最低权限、不硬终止及正常 stopped 意图；测试通过前不替换正式任务。依据为微软的 [RepetitionPattern.Duration](https://learn.microsoft.com/en-us/windows/win32/taskschd/repetitionpattern-duration) 与 [MultipleInstances](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-multipleinstances)，实际可用性仍以本机原生进程和自然周期为准。

新 watchdog 脚本最终 65 项纯回归通过；实际独立 `19063` TEST `a909b9dd…`／修订 `5ac0dd…` 的过去 StartBoundary 自然初启、守护进程 87 后下一自然周期恢复、正常停止后的自然空周期均通过，**全程没有 Task.Run**。源请求为零，原异常结果保持 unknown；正常停止七原生退出 0，Task 精确删除后四端口空，原 runner／Native／外层均退出 0。原件 `.local/monitor-watchdog-test-20261207/6b7ef9a8e8cf456088f8b8b37b2419e2/`。实际观察到的恢复时间不作为 SLA；此链仍不是 Windows 重启或登录实测。

新任务使用 Logon 加 PT1M 无期限重复触发、StartWhenAvailable、IgnoreNew 和不硬终止；不再依赖 RestartOnFailure。新版比较器仅规范微软允许省略的 TimeTrigger Enabled=true、StopAtDurationEnd=false，以及原开始边界的等价本机时区表示；原实际注册 XML 先保存再比较。首个注册后的默认 XML 比较失败保持原 unknown，未写成通过。新脚本为 `scripts/monitor-watchdog-task.ps1`，原版本保留。

## 正式 Watchdog 最终迁移

正式 profile 与修订仍为 `96b19…`／`71bebb…`，后端源码仍为 `c27df349…`；只替换任务编排，不建库、不改原封存或来源权限。当前任务为 `LaicaiMonitorWatchdog_96b19e2b12a8405d8343b17081e07a40_71bebbfbf05c420088fff1bca511b18c`，新监督运行 `dacbce888dbb4f5a9f83b6af3612e1fb`、采集运行 `49a638d91b15481499e5553e3b46a5ff`，由自然周期启动，未调用 Task.Run。

原七个进程完整合作停止后，首迁移 runner 在复制一份并不存在的 supervision/STOP 记录时失败；监督停止意图实际位于原 commands 文件，采集 STOP 位于原 run。原 `ef668…`／父退出 3 保持 unconfirmed，其已独立确认的七原生退出 0 与正常完成票据不改标。续接先重验这些原票据、实际停止命令与原任务 XML，再移除旧任务、安装新 watchdog、显式 resume 并等待自然启动；没有重复 STOP 或复活旧任务。

最终续接原件：`.local/monitor-watchdog-rollout-20261207/83d24ac16c3245e19a6c55c7b2c5843f/3026b99d767f49feb6cebf4bc60426ef/`，原 runner／Native／父与外层 session75143 实际退出 0，包含独立 `collected-terminal.json`。同六字段数据库、原不可变历史前缀、零规则／命令／候选保留，79 表仅 runtime 变化，其他 74 表及 15 序列保持。原 source journal 17 条完整保留，第 18 条只是新 activation，`05:03:32.471790Z → 05:08:32.471790Z` 至少 300 秒，新代就绪时尚无来源请求。

Root 独立 `artifacts/monitor-watchdog-independent-current-20261207-0aabe3be/` 复核新七原生 live／句柄关闭、原六字段身份、实际 runtime、公開空态与 60 秒观察，无 admission violation。随后 `artifacts/monitor-watchdog-live-check-20261207-c6820cf5/` 实际记录到首次来源成功 `05:08:36.329104Z`，报价数从 30 增至 32，正式规则／命令／候选仍为零。该 GET 已处 scheduled 快照阶段，不把当时快照称作当前新鲜报价；公开应用仍无数据库和来源。

多日观察继续沿同一不可变修订记录两个监督代，报告仍 pending，实际迁移间隔保持可见。下午真实下穿与非空真实历史恢复另行补证，不由正式零规则的切换推定。

## 真实非空历史恢复

[下午真实下穿有限验收](acceptance-tencent-below-monitor-20261207.md)先完成四次原自然行情采样、14 个 ETF 下穿测试候选、三阶段四宽、原期限自然到期和原正常停止。保持这份原成功记录；后续重启测试不是又一次真实下穿。

Root 以实际 Tool／Popen／Native 终态建立闭合 v3 交接，计划为 `.local/tencent-below-recovery-handoff-20261207/75c18a6438fd428b9b1c075fa6e028af/plan.json`，SHA `d7d30340a4f894f2e5b045bdf35e8434a023618536fda797b140e355a01f6871`。该版本独立绑定 Windows venv launcher／interpreter／driver 及等待 Python 的原 100ns 身份、父链、实际退出和 stdio；不放宽旧 v1/v2 边界。额外捕获发生在进程仍活着时，没有声称 launch 时已持有全部解释器。本次实际 Tool 及各 Python 层均为 0，PowerShell 其它非零退出的惯性诊断未用于补造成功。

目标仅为原自有 TEST `2965330fb4ce4bfb9e0083042bb83add`／修订 `3acc74fd011643149c5104b8fdcb7f0e`，沿原六字段数据库身份，不建替代库。新入口及原冷恢复工具共 171 项纯回归通过；原数据为 **8 报价／96 规则／96 命令／20 提醒**，14 个下穿及 6 个非目标上穿保持各自原方向。

实际 `existing-recovery-acceptance/da5ffdac710944e2b6f094f7f319085a/` 完成首次新版启动、host86 后恢复、supervisor87 后按原票据重新启动、正常停机与 stopped probe、显式 resume 后再正常停机。四代逐列核对全部报价／命令／提醒相等、无额外尾部；96 条原非空比较基线均清空，其余规则字段、版本与阈值不变。79 表仅规则基线和 runtime 变化，其他 77 表及 15 序列保持；四代完整预算仅有四个至少 300 秒的 activation，上游请求为零，没有注入行情、时钟或 SQL 造数。

原 runner16532 的 Popen／Native／父与工具 session40874 实际退出 0，两次正常停机各确认七原生退出 0／句柄关闭／排空。12 份实际正常 GET 正文和 metadata 重开通过，四个 runtime UUID 匹配最终源码 `c27df349…`，四次本机 public 空态保持。异常代仍为 unknown，20 个事件全部字段和原期限保持。开始恢复时这些提醒已在前一真实链自然到期；本链未证明未过期候选撤回或恢复后的新来源采样。

原件与独立重开审计位于 `.local/existing-monitor-recovery-runner-launch-20261207/a8ed30c305c9dbc46eebacc461140d32/`。Root 另逐列重算四代历史和 12 份实际 body hash，另一 agent 有限只读 peer 无阻塞。TEST 四端口已释放，数据及原失败保留；旧 f97e pending TEST 任务仅经原进程／四端口／XML 准入后禁用 Enabled，未删未知锁或数据库。

实际整机重启／登录及至少三个真实来源日期的多日稳定性继续待验；正式每分钟只读观察持续运行，不用本日有限成功勾选多日项。

## 收尾状态

最终聚合回归 387 项通过，覆盖新版恢复／观察器、冷恢复与真实历史入口、下穿浏览器编排及两代 Task 工具；Ruff 和格式检查通过。此前原运行／部署／Windows 组合 245 项、intraday 六文件 155 项、来源／driver 223 项及两个明确 opt-in 跳过保持各自原范围，不合称全项目回归。

`artifacts/monitor-final-state-20261207-38ffc1c5/` 为 13:33 的实际正式复核：原新七进程仍 live，源码 `c27df349…`、监督 `dacbce…`／运行 `49a638…` 保持；当前源代 5 次实际尝试，四段开始间隔为 `300.252036 / 300.298527 / 300.260109 / 300.297021` 秒，没有把它们当 SLA。该次 API 处 scheduled 快照阶段，最后成功为 `05:28:37.420065Z`，不称当次 GET 为新鲜。正式规则和提醒仍为零，public 应用空态，审计句柄关闭。

新 watchdog 原 status 命令实际退出 0，任务 enabled／state4／hidden instance1；原 `LastTaskResult=-2147020576` 保持原值，不拿它代替实际七进程、API 和来源健康证据。观察器已有 72 份原件、一个实际来源日期、无 admission violation；报告保留迁移观察间隔并明确不足三日，仍为 pending。

旧 f97e pending TEST 任务经严格原 XML、原退出票据、四端口空及零实例准入后仅禁用 Enabled；两个 19063 TEST 任务已不存在。原 unknown、空锁目录、数据库与所有失败原件保留，未递归删除或接管。记录见 `.local/monitor-task-pending-disable-20261207/d7722ae8574644f28110506fb4dac88c/`。本轮没有源码提交／推送或 Pages 资产发布，公网行情保持关闭。
