# 股票资料自动核查工程验收

> 阶段留档：本文记录10-20较早的受控8040工程验收及当时失败，后续日常入口已另建0033新库并完成切换、17:41由正常Worker取得新完整批次，见[当前启动验收](current-local-start-20261020.md)。下文测试数、旧0032运行边界和SOURCE_REJECTED均保留当时含义；后续成功不改写该失败，也不证明到期/重启/多日稳定性。

## 结论与范围

2026-10-20完成`XSHG:600519`独立自动核查的有限工程单元：同一个Worker与`--once`共用会话锁、持久计划和发布者；股票资料、来源收据与核查成功分别保留时点。页面核心区不增加运行数字，底部状态、计划和依据同页展开。方案取舍见[核查设计](stock-profile-refresh.md)。结构仍为`0033_stock_profiles`，无新增迁移、依赖或金融许可。

这不是完整T24、真实新批次成功或日常全栈切换。当前8000仍是已加载的0032后端，未迁移或切换日常库、未重启其研究Worker，也未访问此前0028保留库；5173的新前端严格要求13项扫描，不兼容旧12项响应。独立8040仅供本次验收，已停止并清理。

## 实现与故障边界

- 默认关闭的独立股票采集配置；成功12小时后核查，失败从尝试开始按15、30、60、120、240、360分钟退避。未到期或锁被占用不采集，未确认结束不假定进程已退出。
- 固定物理数据库连接、PID、数据库和实际会话锁核验；来源IO前先提交尝试，IO期间不持事务。提交确认丢失不被覆盖成失败，清理不确定时丢弃原连接。
- 同事实重取只新增不可变来源收据、不改原快照；A→B→A可复用A事实，仍视为展示改变而非“创建新快照”。发布、展示能力和成功状态原子提交，撤回权限不由采集重开。
- 15键/七状态GET使用一致只读快照，不联网、不发任务。成功状态关联的外层及全部七项来源收取时点必须落在本次尝试窗口；合法hash的旧收据也不能冒充新成功。失败/进行中仍可保留上次真正成功依据。
- Worker、扫描API、异常引用和前端统一13项`worker_scan.v3.*`；只接受当前协议。扫描`returned`不等于来源成功、业务完成或持续在线。任务提醒来源与Worker扫描独立计数。
- 浏览器只读按钮不触发采集；状态过期不展示旧健康结论，503保留可信带日期资料，403联动撤回资料/核查缓存并取消旧请求。

## 自动化回执

| 范围 | 最终结果 | 本机回执 |
| --- | --- | --- |
| 后端非integration全量 | 8,607通过，1,303集成项未运行 | `artifacts/stock-profile-refresh-backend-full-final-20261020.xml` |
| 股票刷新真实PostgreSQL/HTTP | 35通过 | `artifacts/stock-profile-refresh-pg-final-20261020.xml` |
| 原基金核查PostgreSQL回归 | 14通过；不与首次混合报告相加 | `artifacts/stock-profile-refresh-fund-pg-final-20261020.xml` |
| 完整13项扫描、所有权/策略/只读API | 1通过；来源和操作库均为本次新建自有库 | `artifacts/stock-profile-refresh-full-scans-owned-pg-20261020.xml` |
| 前端全量及实际HTTP DTO跨栈 | 3,657通过，3项既有独立opt-in未启用 | `artifacts/stock-profile-refresh-frontend-full-accepted-20261020.xml` |

股票PG验证覆盖并发锁、IO无事务、未到期零IO、同事实新收据、A→B→A、撤权、崩溃退避、物理会话丢失、服务端已提交但确认丢失、坏最新收据、成功窗口与真实只读HTTP。七状态与13项完整HTTP响应进入生产前端解析器；注入的工程时钟不作为真实采集证据。各测试只迁移并清理其自有空库，不升级保留/日常库。

Ruff检查、519个Python文件格式检查、ESLint、Prettier、TypeScript及生产构建通过。仍有既存的主包超过500kB提示（最终约965.83kB），未通过调高阈值掩盖。后端两项框架弃用警告保留；首次及定向重复运行不与最终全量相加。

首次混合回归中，14项基金用例通过，但完整扫描用例因逻辑admin占位名并非实际源库在隔离预检失败。保留该红回执`stock-profile-refresh-existing-pg-regression-20261020.xml`；随后给它创建正常迁移的自有外层源库，再由原测试创建独立操作库，通过全部原门禁和指纹核验，双库清理。不将占位名改指日常库，也不放松隔离检查。

## 实际来源与页面

本轮独立探针定位为`login/client_transport_rejected`：SDK登录未取得有效响应，基本TCP连接可建立；不足以区分远端停顿与客户端收包/解码问题，不宣称已确认远端故障。诊断只返回有限阶段/类别，不输出SDK原消息、响应、堆栈或连接配置。

有限驱动[accept_stock_profile_refresh_ui.py](../backend/tests/accept_stock_profile_refresh_ui.py)先向新0033空库发布已捕获的真实批次，严格保留`2026-10-20T07:04:22.734433Z`及七项原时点，再在单次工程扫描周期中调用共享`check_once`**一次**。实际结果为`STOCK_PROFILE_REFRESH_SOURCE_REJECTED`：北京时间16:56:50开始、16:57:08结束，下一计划17:11:50；无成功核查记录，旧事实/收据未改写。其他producer为明确标注的无副作用工程入口，不是持续Worker或其他业务成功。

浏览器直连该实际HTTP服务，无路由夹具：1440×900、1024×768、390×844的文档宽/可用宽分别为1425/1425、1009/1009、375/375，无横向溢出。实际展开核查详情、重新读取和13项扫描；核心区仍只展示股票事实。最终构建重新加载后，工程扫描因未再运行、自然超过180秒而显示待核对，未伪造持续心跳；浏览器未发现warning/error。320px全局边界仍按[TODO](../TODO.md)单独待验，不包含在本次通过范围。

![桌面核心信息](assets/stock-refresh-20261020-desktop.jpg)

![手机核查同页展开](assets/stock-refresh-20261020-mobile-plan.jpg)

其余截图：[桌面资料布局](assets/stock-refresh-20261020-desktop-plan.jpg)、[平板计划](assets/stock-refresh-20261020-tablet-plan.jpg)、[手机首屏](assets/stock-refresh-20261020-mobile.jpg)、[13项扫描](assets/stock-refresh-20261020-scans.jpg)。截图只证明当时可见状态，不证明持续在线或未来计划已经执行。

`artifacts/stock-profile-refresh-ui-live-20261020.json`最终状态为`browser_complete_readonly`：浏览器前后全库/结构/序列指纹逐项相等，数据库name/OID/owner/创建标记未变。已停止原Popen句柄对应API、释放连接，并经原租约复核后只删除自己创建的验收库；8040监听消失。真实捕获与验收回执保留，可重新创建测试目标，不涉及用户业务数据删除。再次只读确认日常8000为ready、原API/前端/Worker PID均仍运行。临时浏览器标签已关闭、视口覆盖已恢复；有限视觉/HTTP子项通过，持续运行总项不勾选。

验收API日志61行均为封闭JSON，无ERROR/CRITICAL，未检出本机密码、DSN或堆栈；检查只输出汇总，不输出原始敏感值。这是本次有限日志核验，不替代完整安全审计。

## 复验与后续

离线全量使用当前已安装环境：

```powershell
.\backend\.venv\Scripts\python.exe -m pytest backend/tests -m 'not integration' -q
npm --prefix frontend test -- --maxWorkers=4
npm --prefix frontend run lint
npm --prefix frontend run format:check
npm --prefix frontend run build
```

PG/UI驱动还要求显式验收、隔离与采集开关及私下配置的逻辑admin目标；不在命令或日志中写凭据，不直接指向日常库。驱动拒绝覆盖已有回执/停止标记；停止后只按name/OID/owner/创建标记清理自己创建的库和原Popen句柄。

后续仍需当前全栈受控切换、真实完整重取、自然到期、实际重启保持计划及多周期故障恢复。精确市值、完整TTM股息率、个股历史/研究/模拟各有独立门槛；Q2财报、舍入股本与部分分红记录不被提升为现行全覆盖能力。
