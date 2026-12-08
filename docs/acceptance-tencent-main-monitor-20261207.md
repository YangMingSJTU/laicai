# 腾讯本机主行情源与盘中验收（2026-12-07）

用户明确授权腾讯作为本机主行情源，efinance 保留显式可选，继续五分钟采集，验证盘中新鲜度和买卖候选提醒；公网行情不开放。

## 当前部署

- 新专用 profile：`C:/Users/40144/AppData/Local/LaicaiMonitor/96b19e2b12a8405d8343b17081e07a40`。
- 当前任务：`LaicaiMonitor_96b19e2b12a8405d8343b17081e07a40`；安装与运行请求命令退出 0。
- 原运行：`ebb91959aeee4643879960af4f5db531`；固定 `provider=tencent`，只采 `600519`／`510300`，原 300 秒周期不变。
- 腾讯配置：`LaicaiMonitorSources/d1e0fa3881324e56a5795892abb693ce/relay-config.json`，隔离标准库环境完整封存。
- efinance 可选配置：`LaicaiMonitorSources/5a33b195164e4eb7bdf4c840ce92c3e0/relay-config.json`，显式 v2／`provider=efinance`，没有启动或自动切源。两种来源不能同时占用生产中继端口；切换须原实例正常停止并重新准备 profile。

以上来源配置位于 `%LOCALAPPDATA%` 的私有目录。新库为本轮新建，不迁移、接管或重新标记旧日常／研究／监控数据库。

旧 `1ccd97f639274604a77e19ee65735b17` 在机器重启后离线，原 `49fe…` 的 active／running.lock／postmaster.pid 保留。其旧 PID 2708 当前显示为出生于重启后的 svchost，但原生最小查询被拒，当前退役 guard 仍为 unconfirmed。未把 WMI 微秒时钟冒充原 100ns 进程凭据、未放宽 guard、未禁用旧任务或删除锁；新实例采用独立目录。原运行 unknown 保持。

## 发现的时钟问题

腾讯已返回实际 HTTP 200 和完整盘中正文，但首份来源时间领先本机接收时间：

- 实际接收：`2026-12-07T01:55:09.732142Z`。
- 两只证券原行情时间：`01:55:13Z`／`01:55:14Z`。
- Windows NTP stripchart 三次测量中两次超时、一次成功，报告本机慢 `7.6297315` 秒；后续独立测量仍为 `7.6429412` 秒。
- Windows Time 服务 Running，但状态为 Leap=3、Stratum=0、Free-running System Clock、无已确认成功同步，不能以服务 Running 或命令退出 0 判为同步成功。

未来时钟 guard 因此正确拒绝此前报价，状态为 `INTRADAY_SOURCE_CLOCK_INVALID`。没有改来源时间、接收时间、180 秒新鲜度窗口或五分钟间隔。

常规 `w32tm /resync` 被 Windows 拒绝访问（0x80070005）。用户随后要求直接代为操作；直接启动设置程序没有可控制窗口。一次管理员 resync 启动返回退出 0，独立时间状态和 NTP 测量仍证明未同步。后续时间服务器修复的管理员启动被系统取消（1223），脚本未执行，原 NTP 配置 `time.windows.com,0x9` 未改变。这些失败原件均保留。

之后通过 Windows 日期和时间设置 URI 打开页面，用户亲自同步。独立 NTP 三次均成功，偏差为 `+0.0018224`／`-0.0055796`／`-0.0032399` 秒，原输出保存在 `.local/tencent-clock-followup-20261207/8e606baac0ee4b3ca050639ea2c36a6f/`。同次 Windows Time 状态查询报告服务未启动；它不替代 NTP 对当前时钟的验证，也不证明未来持续同步。

主后台原自然采集在 `02:15:20.201864Z` 收到两条有效交易时段事实：ETF `4.080`／源时间 `02:15:17Z`，股票 `1513.02`／源时间 `02:15:16Z`，来源到接收延迟分别为 `3.201864`／`4.201864` 秒。实际 API 为 ready／scheduled，来源腾讯，无错误，五分钟周期保持。首次成功位于该 run 的第五次或后续尝试；原四份不可变 captures 均为旧时钟失败，未修改采证上限或补造生产原始响应。

下一次自然成功采集为 `02:20:20.565502Z`，相隔 **300.363638 秒**，原 GET／间隔记录见 `.local/tencent-main-fresh-20261207/b85e17ba03df4ee59392db84e3281413/`。两次均在真实连续报价窗口，未缩短等待。

本机普通构建四宽实际读取通过：`artifacts/tencent-main-snapshot-ui-20261207-96b19e2b/`。另外对其中八份实际 monitor body 重新核对原字节哈希、UTC 时序和每个来源年龄 `<180s`，最大为 `100.465942s`，见 `freshness-oracle.json`。这证明此次实际页面读取时新鲜，不能把后续 180–330 秒保留快照一并称为新鲜。

原件：`.local/tencent-main-cutover-20261207/ee35a4a0740943bea85d410b5236566d/`，包括实际 HTTP、原生诊断、NTP／时间服务原输出、未成功的同步观察和独立公开边界核验。原中继 body、headers 和 source／receipt clocks 仍在该 run 的不可变 captures 中。

## 验收准备与边界

独立新 TEST 根为 `C:/Users/40144/AppData/Local/LaicaiMonitorTests/2c52c84f17474a84b929818ae04edea1`，中继 18063，与生产 8063 分离。只完成初始化与正常初始 PG 停止；时钟问题解除前没有启动实际来源验收。解除后首个 runner 入口因 `-I` 隔离模式找不到同级工具模块退出 1，检查确认没有 runs／active／running.lock 或来源监听，未启动 PG／采集器；原失败保留，工具随后定点修复入口和独审发现的验收边界。

新增正常链 runner `scripts/verify_tencent_monitor_live.py`，规则只存在 TEST 库：首实际样本后冻结一组明确阈值，第二样本仅建立基线，第三样本起用独立十进制 oracle 核对真正发生的穿越。不会后见修改阈值、合成源行情、伪造时钟或压缩 300 秒等待；真实未穿越记待验。浏览器三阶段脚本分别核对新鲜快照、实际候选和原期限到期后的历史记录，不能把 180–330 秒旧快照称为新鲜，也不续写提醒期限。

准备阶段基础 intraday 六文件回归 155 项通过，runner 初版 27 项、浏览器新脚本 14 项纯 TEST 边界通过。独审随后修正了 SQL 原列时钟的事务级 UTC、首样本 raw／SQL／HTTP 绑定及失败清理必须持有原实例权限的边界。单元回归不等于实际盘中或浏览器证明，最终真实结果见下节。

随后独审补齐隔离入口、严格 UTC 表示比较和浏览器完成交接，runner 51 项专项通过后启动真实 TEST：原 run `a1286b2c8da74098b0fe8cfb631dc284`，输出 `2c52…/live-source-acceptance/61f2185027db43c782aa45017571555e/`。首份实际原始正文→SQL 两事实→正常 API 绑定及 96 个冻结 TEST 命令（192 次 POST、96 次原命令 GET）均已核验；后续只读轮询中断，第二样本之前退出，整体 `unconfirmed`／原 runner exit 2。未留下失败请求的异常种类或响应正文，不能确定根因；不以连接复用假说充作诊断结论。

该失败 TEST 已由原 STOP 正常退出：外层 runner 的失败不重标，五个原服务进程退出 0、原票据／句柄关闭／端口释放独立通过，库保留。其浏览器直到原服务停止后才导航，原 Node exit 1、0 份响应，记录 `artifacts/tencent-live-browser-fresh-20261207-8430af14/`；这不是来源失败，也不算页面通过。

重跑采用全新专用 TEST 根 `C:/Users/40144/AppData/Local/LaicaiMonitorTests/7465e4f06f674679a03e275cd2dae52c`，不复活旧实例或覆盖旧记录。验收读取改用明确短连接并补写每次请求的不可变 intent 和闭合失败种类；原 HTTP 五秒时限、生产 300 秒周期和 180 秒提示期限不变，不加自动重试。启动时生产新鲜度和主页面已有独立证明，后续真实候选／到期结果另行核验。

新 runner 最终 53 项专项通过；原 295 份 HTTP 正文／headers／hash、T0 原 GB 正文／SQL／API 和 96 个原命令的离线重放另存于前一输出的 `offline-replay-80ac40052cd24c9e9addccd52563f8a2/`，不重标原失败。

新 TEST 原运行 `c864cc55d20b4fcb887d85dc69d3b5fb`，输出 `7465…/live-source-acceptance/8fed736a39a64ab19ed2fd96dd92e943/`，原父记录 `.local/tencent-live-runner-launch-20261207/0bb5194075a04d0c9bfd67d2cd4d3b36/`：

- 首样本接收 `02:31:27.185623Z`，ETF `4.072`／stock `1524.48`，原 wire／SQL／正常 API 全绑定；原名称、小数字符串和 UTC 时间保留。
- 首份四宽 fresh 浏览器为真实 Node exit 0，64 份响应、8 个 monitor GET，全部为实际 GET；body／静态构建 hash、实际窗口和浏览器关闭已重开核验。原件 `artifacts/tencent-live-browser-fresh-20261207-09c81007/`，没有覆盖前轮拒连失败。
- 首样本后冻结 96 条 TEST 条件：24 个半 tick 网格 × 买／卖两种 side × 上／下穿两种 direction，均在第二采样前完成正常 API 初次 POST、原键重放及原命令 GET。两种 side 仅用于独立核验提示标签，不是交易建议或生产规则；实际发生的 direction 另行记录，不把两种标签冒充两个方向均已穿越。
- 第二自然样本接收 `02:36:28.701304Z`，原来源请求间隔 **301.470379 秒**，ETF `4.073`／stock `1522.83`。SQL 4 条报价、96 条规则、96 条命令、0 条事件；全部规则只建立 T1 基线，原 version／threshold／updated_at 保持，没有追认 T0→T1 穿越。

## 最终有限验收通过

新 TEST 实际完成三次采样，原来源请求开始间隔 **301.470379／300.276578 秒**，没有用第四次上限冒称四次实测。第三次接收为 `02:41:29.102343Z`，全部实际原始 GB 正文／HTTP headers／SQL 事实／正常 API 与独立十进制 oracle 对齐。

本次真实发生的是 **上穿**：ETF `4.073 → 4.074` 跨过原冻结 `4.0735`，产生买／卖各一条；股票 `1522.83 → 1524.50` 跨过六个原冻结半 tick 阈值，产生买／卖各六条。共 14 个事件，buy=7、sell=7，direction 全为 `cross_above`。实际下穿未发生，正向下穿仅有独立回归，不借两个 side 标签冒充两种真实方向。

原事件截止时间为 `02:44:25Z`／`02:44:26Z`，按真实时间自然到期后，实际 API 中 14 个 `active` 全部变为 false，除该字段外与原候选逐字段相同；价格、阈值、版本、两条原 quote ID、source／receipt／trigger clocks 和截止时间均不续写。UI 保留历史记录和原期限，未声称已经新增逐行“已过期”徽标。此时源报价仍在 330 秒历史快照保留期，不能称作新鲜报价或当前有效候选。

三阶段均为实际普通构建／正常 API／四宽浏览器，原 Node 各退出 0、`browser.close` 完成且 `isConnected=false`，每阶段 64 份实际正文／8 个 monitor GET，静态文件字节与冻结构建逐一相同：

| 阶段 | 原件 |
| --- | --- |
| fresh | `artifacts/tencent-live-browser-fresh-20261207-09c81007/` |
| candidate | `artifacts/tencent-live-browser-candidate-20261207-9ccd6955/` |
| expired | `artifacts/tencent-live-browser-expired-20261207-d5f65efe/` |

独立重开三阶段共 192 份正文／132 份静态响应，实际 1440／1024／390／320 均通过。到期阶段的正常 Node 完成后在原 45 秒交接窗口内写入绑定 run／manifest／proof hash 的独立回执，owner 核验成功后才发原 STOP，不以等待或自报 status 代替浏览器完成。完整汇总见 expired 原件目录 `three-stage-independent-audit.json`。

全库前后快照重开 79 表／15 序列：仅五张监控表变化，报价 `2 → 6`、规则 `0 → 96`、命令 `0 → 96`、事件 `0 → 14`，runtime 原一行更新；其他 74 表 hash、15 序列原 `last_value/is_called` 完全不变。没有订单、账户、研究或模拟操作。

原 STOP／launch／ready／result／completed 哈希及五个原生进程身份均闭合：原 host launcher 退出 0、五个原生进程退出 0、句柄关闭／relay 排空／四个 TEST 端口释放。原 runner PID 33712 实际退出 0，原外层 exec session 39487 实际退出 0；`collected-terminal.json` 和 `database-delta-audit.json` 保存在 `.local/tencent-live-runner-launch-20261207/0bb5194075a04d0c9bfd67d2cd4d3b36/`。stderr 35346 字节／411 行均为闭合 INFO 诊断，不含 ERROR／traceback。失败入口与前轮 unconfirmed／独立正常停止原件不重标。TEST 数据目录保留、实例已停，不接作生产。

最终生产复核：`.local/tencent-main-final-20261207/b1bedaf214b746288561d57a63d1a035/`。原生产 `ebb919…` 保持运行，当前腾讯新鲜报价正常，300 秒周期保持；正式库仍为 **0 条规则／0 条提醒**，测试条件没有写入日常配置。efinance 可选配置保留。实际公网 HTTPS 空态／精确 CORS／公开 POST 405／私有路径 404 再次通过，公网行情仍关闭。

本轮证明当日有限的真实盘中新鲜报价、上穿条件下两类候选及自然到期链。未证明实际下穿、自然断流恢复、Windows 异常重启自动恢复、持续校时、多日稳定或交易策略有效性；不会把上面的纯 TEST 边界或本机用途扩展成公开展示许可。

## 公网仍关闭行情

本轮实际 Funnel HTTPS 返回 200／unconfigured，`source_id`、成功时间均为空，标的／规则／提醒数组均为空；Pages origin 精确 CORS 保持。公开 allowlist 的 POST 为 405，私有账户路径为 404。实际 body 和 headers 已保存到上述独立原件目录。未修改 Pages 资产或推送源码，公开应用未连接数据库或行情源。
