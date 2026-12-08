# 个股日线自动核查与同页状态

状态：有限单元验收通过，见[验收记录](acceptance-stock-daily-refresh-20261021.md)；继0040独立盘后日线有限单元。不切换日常0033，不部署，不扩研究/预测/模拟许可。

## 目标与取舍

让固定600519在正常Worker内按计划核查，并在走势图旁显示可验证的最近/下次状态。事实时点、收取收据和核查完成各自保留；页面重读不能触发来源IO。

| 接入方式 | 可行性 | 实施效率 | 当前约束兼容 | 架构 | 变更风险 |
| --- | --- | --- | --- | --- | --- |
| 现有Worker＋独立计划/GET | 已有持久metadata与会话锁可用 | 复用成熟边界，无新增服务/表 | 保持0040/62表及日线六字段协议 | 可变状态与不可变事实分离 | 须完整更新14/v4扫描，采用 |
| 独立定时进程＋并入日线GET | 可行 | 初接快，但增启停/并发/故障面 | 会把状态过期绑到报价并增加运行入口 | 重复现有调度和所有权职责 | 自用项目维护负担较高，不采用 |

比较两种方式，推荐第一种：复用现有一个Worker和PlatformMetadata，不建设通用任务框架；代价是必须显式同步扫描及调用者，不能把漏接项默认为关闭。

## 后端合同

独立`stock_daily_refresh.v1.schedule/result/receipt`三键，canonical数组均≤128字符，使用独立物理会话advisory锁`(600519,40)`。CLI `--once`与Worker共用一次due检查，不保留绕开计划的强制采集路径；原正常不可变publisher不改。未启用默认无外采；首次立即检查，成功后下一个北京时间17:35（每天，含非交易日的来源核查），失败15/30/60/120/240/360分钟退避，失败计数上限6。后台每分钟扫描不是一分钟采集，更不是17:35 SLA。

先原子登记in_progress，再在SQL事务外运行原45秒有界源。完成时再次核锁、权限、最新事实和实际时序；新事实/收据及成功计划同事务提交。同内容仍追加新收据并保留首次事实时间。未知COMMIT不另写失败；未知源退出保留in_progress并上抛，不跟发或伪称终止。90秒内显示in_progress，其后未到重试点为unconfirmed，到期为overdue；GET不修复状态。

`GET /api/v1/instruments/XSHG:600519/stock-daily-refresh`采用head健康检查、单RR/READ ONLY、禁flush；坏状态/最新事实拒绝，无来源IO。DTO `stock-daily-refresh/v1`十五字段：contract、instrument_id、checked_at、expires_at、collection_enabled、state、last_attempt_at、last_finished_at、last_success_at、next_attempt_at、consecutive_failures、outcome、reason_code、snapshot_id、receipt_id。状态固定disabled/not_recorded/in_progress/unconfirmed/scheduled/retry_wait/overdue；outcome为in_progress/published/unchanged/failed。成功next为下一17:35，失败next基于attempt；投影TTL≤60秒并受状态转换点约束。成功引用必须绑定原收据及该次源时点，不能把旧收据伪装成新检查。

默认开关仍`LAICAI_STOCK_DAILY_DISPLAY_ENABLED=0`，API配置关闭不是展示撤权。固定初始未收取身份可以首次核查；已有历史后的权限撤回不自动恢复。新Worker完整14项/v4扫描、独立stock_daily开关；旧13/v3不是兼容回退。结构头仍0040，旧实际运行证据按原源指纹/协议留档，不能只凭同schema借用。

## 页面与验收

独立状态hook与轻量行内组件置于图表脚注附近，空态也能显示核查说明；默认只保核心状态和最近成功，详情同页展开。状态请求失败/过期只撤状态，不清报价；明确403展示撤权才撤下日线。可见页面每60秒读取本机状态，隐藏/卸载取消并拒迟到，关闭后台轮询和自动重试；monotonic时钟决定TTL，不由浏览器猜测后台逾期。

每个新成功receipt最多触发一次普通日线GET更新同一报价/图；核查失败不撤既有可验证事实，不拼接不同快照。证明计划不等于Worker在线或采集成功。保持资料自己的日期、完整数字及四宽同页布局。

- [x] 严格纯合同、物理lease、持久due检查、同事务事实/计划、CLI共用入口。
- [x] 14/v4 Worker/API/提醒/前端完整接线与当前工具预期；不改金融业务。
- [x] 独立GET/decoder/hook/行内状态及错误/可见性/迟到/自动重读回归。
- [x] 新自有空TEST库并发、重启保持、失败/未知与纯读；实际正常Worker＋API＋四宽页面另验。
- [x] 同步文档与清理自有资源；不把合成到期时钟或一次成功当成多日恢复，不升级原库。

已完成10项新自有PG工程测试，包含发布后时钟回退的红测与修复：成功完成时间不得早于本次新收据登记；已确认回滚后的失败完成时间重新读取。未知COMMIT仍不另记失败。真实正常Worker首次采集、独立重启与四宽页面本轮另行实际通过，30个自建库及临时进程清理独立确认；自然17:35到期、连续常驻、多日恢复仍待验，不勾T24总项。
