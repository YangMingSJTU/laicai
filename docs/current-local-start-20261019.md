# 当前本机空库启动验收

> 10-20当前运行另见[新启动验收](current-local-start-20261020.md)：8000/5173及唯一研究Worker已切至另建0033空库，临时8041与旧0032进程已停，旧库原样保留。本页只保留10-19历史验收，不是重建新库或重启旧库的指令。

> 版本边界：本文记录10-19启动时的0032代码、数据库及实测结果。该库未升级或复制，旧进程现已停止；当前代码仍拒绝0032，不能照下文历史命令重启它或为测试升级。10-20采用另建0033新库而非原位升级，不降级、不改标签、不绕过门禁。股票早期展示范围见[独立记录](acceptance-stock-profile-display-20261020.md)，当前新批次与装载结论以顶部新记录为准。

> 核查版本补充：股票CLI与Worker共用默认关闭的独立计划，当前唯一扫描协议为完整13项`worker_scan.v3.*`，不兼容本页历史12项v2。独立受控8040曾一次真实核查SOURCE_REJECTED，见[阶段验收](acceptance-stock-profile-refresh-20261020.md)；后续新库成功不抹去该失败或改写旧07:04:22Z批次。新库到期、重启保持及多日恢复仍待验，见[股票核查边界](stock-profile-refresh.md)。下文10-19数字、命令及截图均保留原验收含义。

## 选择与边界

2026-10-19按用户选择“从空库开始，原库保留不动”执行。本次只创建、迁移并运行新目标，不访问、升级、复制原日常/保留库，也不恢复8030–8037历史预览。没有为新空库备份旧库；这是新建，不是覆盖或升级。

| 项目 | 本次实际结果 |
| --- | --- |
| 数据库 | `laicai_local_20261019`，OID `469193`，owner `laicai` |
| 初始状态 | 从`template0`创建，迁移前0张public业务表，唯一创建标记 |
| 当次结构 | 正常迁移至`0032_fund_profiles`，51张public基础表，队列初始化完成 |
| PostgreSQL | `127.0.0.1:15432`，仅本机监听；沿用现有集群，不重建集群 |
| 页面 / API | [市场页面](http://127.0.0.1:5173/?page=market) / [API就绪检查](http://127.0.0.1:8000/api/v1/ready) |
| Worker | 当时0032代码的`python -m laicai.worker --research-only`，一个实际独占会话 |
| 配置 | API与Worker的行情、分配、资料、异常观测四开关均为`1` |

凭据只通过进程环境传递，不写入命令参数、文档或日志。本次没有修改来源许可、开放真实预测/模拟、导入TEST数据或创建金融账户。

## 真实采集与重启

- 正常后台取得`XSHG:510300`的189条真实不复权日线，最新交易日2026-10-19，收盘4.24；2026年日历242个交易日。API就绪及行情、资料、核查、完整扫描、监测读取均返回200。
- 生成1份行情封存和1条**初始化**MA观察；用同批真实日线独立Decimal复算，MA5=`4.2714`、MA20=`4.44105`完全相等。实际生成时间为北京时间22:33:47，已过正式窗口，不将初始化改称正式判断。
- Worker自动核查2026H1官方基金报告：2026-10-19 **22:33:51**成功，下次计划2026-10-20 **10:33:51**（均为北京时间）。报告期为2026-06-30，不冒充当前规模/费率。官方分配已有每份0.123元、2026-01-19除息的一条已知记录，不据此计算完整TTM分配率。
- 12项v2扫描完整、API/Worker配置一致；7项真实/共享入口有新扫描，5项金融入口在research-only模式明确不调度。扫描返回不等于每项业务成功，资料成功另由核查状态证明。
- 先实跑6轮；确认队列无待执行/执行中任务后，只停止身份已核对的本次空闲Worker，再从同一入口启动。API/页面未中断；新Worker再跑2轮，只有1个会话所有权锁，监测周期从6前进到8。
- 重启前后，189条行情修订、1份行情封存、1份资料快照及1条观察的数量与ID集合摘要全部相等；资料最近成功/下一计划及快照ID保持，未重复采集入库。账户、自选均为0。

机器可读实测回执保存在本机忽略目录：

- [重启前](../artifacts/current-local-before-restart-20261019.json)，核对时间22:39:34。
- [重启后](../artifacts/current-local-after-restart-20261019.json)，核对时间22:41:45。

这些是短时真实进程与来源验证，未注入时钟、提前修改到期时间或以`--once`代替常驻进程；不证明下一正式窗口、第二次12小时核查、跨日稳定性或完整T19。

## 实际页面

本次浏览器直连上述新库API，没有路由夹具。桌面1440×900、平板1024×768、手机390×844均已实际查看；手机资料/核查来源同页展开，文档宽与可用宽均375px，无横向溢出。市场显示真实行情、带日期资料和初始化边界；策略工作台为空，模拟盘明确显示0/4许可、无账户，不显示虚构收益。

![当前桌面市场页](assets/current-local-20261019-desktop.jpg)

其余截图：[平板](assets/current-local-20261019-tablet.jpg)、[手机首屏](assets/current-local-20261019-mobile.jpg)、[手机资料展开](assets/current-local-20261019-mobile-profile.jpg)、[恢复正常窗口后的交接首屏](assets/current-local-20261019-handoff.jpg)。截图仅代表截取时点，不保证以后服务在线。

## 当次启动命令与日志（历史记录）

现有进程保留运行，**不要重复启动Worker或照下列命令重启**。以下仅保存10-19成功启动的操作证据，当时工作区与目标库均为0032；如今工作区为0033，须先满足本页顶部的独立切换门槛。本次使用现有`scripts/start-backend.ps1`、`scripts/start-preview.ps1`和标准Worker入口，没有新增兼容服务或绕过执行策略。这些是隐藏的本机进程，不是开机服务，也没有公网部署。

历史操作先核对了进程身份与创建时间、数据库目标及队列状态；不要凭本文的旧PID停止进程。当时各终端的`LAICAI_DATABASE_URL`指向`127.0.0.1:15432/laicai_local_20261019`，凭据从本机私有配置读取且不打印，下列四开关一致为`1`。当前该库仍是0032，不能直接将新代码指向它重启：

```powershell
$env:LAICAI_MARKET_COLLECTION_ENABLED = "1"
$env:LAICAI_FUND_DISTRIBUTIONS_ENABLED = "1"
$env:LAICAI_FUND_PROFILES_ENABLED = "1"
$env:LAICAI_INCIDENT_MONITOR_ENABLED = "1"
```

当次从仓库根目录启动API/页面，另一终端使用已安装的Python环境运行研究Worker；此为历史命令，不在0032库上重跑当前代码：

```powershell
powershell -File scripts/start-backend.ps1
powershell -File scripts/start-preview.ps1
Push-Location backend
& .\.venv\Scripts\python.exe -m laicai.worker --research-only
Pop-Location
```

前两条当时为隐藏启动；Worker示例前台运行，可用Ctrl+C正常结束。API同时提供已构建页面时，`LAICAI_STATIC_DIR`为本仓库`frontend/dist`绝对路径。该次重启未重建或迁移数据库；不能据此声称新增0033后直接重启旧库也可用。当前代码的`LAICAI_STOCK_PROFILES_ENABLED`默认关闭，控制CLI与13项v3 Worker的同一股票到期核查；本页历史0032/12-v2不含stock扫描，10-20已停止并改用另建的新库，不能套用这些历史命令重新启用它。

当时日志位于`artifacts/backend-8000.*.log`、`preview.*.log`、`current-local-research-worker.*.log`及`current-local-research-worker-restarted.*.log`；旧8000日志现另存`backend-8000-pre-0033-20261020.*.log`，无日期通用名已由当前0033 API使用。当时交接确认8000/5173/15432仅本机监听、8030–8037无监听、API数据库ready及模拟关闭；8份日志未检出本机密码、连接URL、ERROR/CRITICAL或堆栈。此为历史有限聚合检查，不是完整安全审计。读取日志不输出环境/原始DSN。完整登录/TLS、安全审计、备份恢复、个股股息率及真实金融闭环仍依[TODO](../TODO.md)逐项验收。
