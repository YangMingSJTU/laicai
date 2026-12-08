# 股票资料自动核查

## 选择与范围

目标是让`XSHG:600519`已有七来源资料按计划重新核验，不复用ETF合同，不引入第二个定时服务。按`plan-design`比较两种方案：

| 维度      | 通用资料调度框架                  | 独立股票核查（采用）                 |
| --------- | --------------------------------- | ------------------------------------ |
| 可行性    | 可统一基金/股票，但需重构已验收链 | 复用现有Worker和元数据列即可实现     |
| 实施效率  | 前期抽象、迁移调用者与回归较多    | 固定单品种合同，分模块验收直接       |
| 约束适配  | 容易混用身份、开关和收据语义      | 股票身份、许可与ETF严格分开          |
| 架构      | 适合来源种类较多时统一扩展        | 更适合当前自用模块化单体             |
| 风险/代价 | 改动面较大，可能影响基金既有计划  | 少量显式重复；暂不承诺任意来源插件化 |

采用独立股票状态与锁，仍由同一Worker编排。本功能始于`0033_stock_profiles`，当前应用头为`0040_stock_daily_display`（62表、91保护、13序列）；核查及本轮可靠性修复只用既有平台元数据，无新迁移、依赖或金融环境重标。`LAICAI_STOCK_PROFILES_ENABLED=0`默认关闭；API与Worker应一致配置，API开关不是Worker在线或展示权限证明。

## 一个写入口与持久计划

Worker的`stock_profiles`项与有限CLI共用`stock_profile_refresh.sweep()`、同一数据库会话锁和持久计划。仅对另行确认的当前版本目标使用：

```powershell
$env:LAICAI_STOCK_PROFILES_ENABLED = '1'
uv run --project backend python -m laicai.market.stock_profile_collection --once
```

`--once`是一次正常到期检查，不是强制采集或绕过计划：锁被占用返回`busy`，未到期返回`not_due`，均不访问来源。不要将当前代码直接指向未升级的日常0033、旧0032或保留库，也不为测试升级它们。

成功后从实际结束时点等待12小时。失败从尝试开始时点按15、30、60、120、240、360分钟退避，上限6小时；连续未成功数在6封顶，页面显示`6+`。当前进行中的尝试不提前计失败；上次未完成的尝试在到期重试时计入。90秒无结束记录只表示未确认，不推断进程已停止，也不抢占持有者的锁。

固定物理连接、数据库与后端PID核验所有权；外部IO前先提交尝试与预留重试时间，来源IO期间无数据库事务。CLI、Worker不能成为两个独立发布者。发布前重核权限、七来源时钟和所有权，事实/收据、展示能力与成功结果同事务提交。提交确认不明不能另写失败；清理不明丢弃原连接，保留未确认边界。

父传输共用55秒截止（原50秒工作＋最多5秒退出确认），启动、IPC和最终准入均计入；不再使用无界`wait()`或Popen上下文隐式等待。子进程50秒绝对watchdog覆盖SDK、解析与flush，socket关闭失败时持锁直接退出，由OS同时回收socket与锁。固定当前src和site-packages，不执行`.pth`；有限阶段/类别诊断不带远端原文、URL、响应或凭据。

源退出未知使用原`STOCK_PROFILE_CLEANUP_UNCONFIRMED`实例保留句柄并隔离该父进程，不发起第二采集；持久状态仍pending，CLI/探针只输出静态`unconfirmed`并退出3。IPC关闭、SQL租约清理的次要错误不能把它覆盖为普通失败。发布确认回滚后重新采样失败完成时钟，若回退到来源结束之前则保持未完成，不伪造完成时点；未知COMMIT不写失败。资料收据仅有来源`received_at`，没有日线链的独立`recorded_at`。

同事实重取保留原快照及原始`received_at`，本次七来源内容和时点另存不可变收据；核查结束又是独立时点。`published`表示本次已核验并发布的事实，A→B→A时可复用原A快照，不保证新建快照；`unchanged`保留同一事实快照并新增本次收据。坏最新行不回退旧好行，不改资金、账户修订、行情历史或研究许可。

## 纯读合同与七种状态

`GET /api/v1/instruments/XSHG:600519/stock-profile-refresh`不接收查询参数，no-store；预检后单一`REPEATABLE READ READ ONLY`快照，不联网、不调度、不修复记录。展示撤回403、未知身份404、查询参数422，坏状态或存储503。

唯一合同`stock-profile-refresh/v1`精确15键：

```text
contract, instrument_id, checked_at, expires_at, collection_enabled, state,
last_attempt_at, last_finished_at, last_success_at, next_attempt_at,
consecutive_failures, outcome, reason_code, snapshot_id, receipt_id
```

时间为UTC RFC3339，保留微秒；`snapshot_id`、`receipt_id`与`last_success_at`同时有值或同时为空。结果仅`in_progress/published/unchanged/failed/null`；受控原因使用`STOCK_PROFILE_REFRESH_`加`IN_PROGRESS/PUBLISHED/UNCHANGED/SOURCE_REJECTED/ACCESS_WITHDRAWN/FAILED`，不输出原始异常或连接信息。

读状态还验证所引收据真实存在、内容有效且绑定对应快照，批次收取不晚于成功时点。当前结果为`published/unchanged`时，批次及全部七份来源收取时间必须均在`[last_attempt_at, last_success_at]`内；合法哈希或既有旧收据不能冒充本次成功。失败或进行中记录可保留此前成功的引用，不把旧成功强行放进新尝试窗口。

| 状态           | 含义                                            |
| -------------- | ----------------------------------------------- |
| `disabled`     | 本API采集配置关闭，可保留历史核查；不是展示撤权 |
| `not_recorded` | 尚无尝试记录，不填零成功或虚构下次计划          |
| `in_progress`  | 已记尝试，尚未结束且未满90秒                    |
| `unconfirmed`  | 未见结束、已过90秒且尚未到重试计划              |
| `scheduled`    | 上次已成功，等待下次计划，不代表持续在线        |
| `retry_wait`   | 上次确认失败，等待有界重试                      |
| `overdue`      | 计划已到，尚无更晚已确认结果                    |

有效期最多60秒，并截到90秒或下一计划边界。页面底部资料来源常显紧凑状态，尝试/结束/成功、下次计划和关联引用原地展开；空资料也能读核查记录。客户端扣除请求耗时并用单调时钟过期，不受系统时间回拨影响。刷新GET只重读记录；403联动清股票资料与核查缓存并取消旧请求，503不销毁仍可信的带日期资料。

## 十四项v4单版本扫描

`stock_profiles`为real范围，位于`fund_profiles`之后，再接独立开关的`stock_daily`；当前完整覆盖为14项，运行记录只使用`worker_scan.v4.*`及明确的`stock_profiles_enabled/stock_daily_enabled`。Producer、API、前端及平台异常引用同步要求完整覆盖，不兼容旧13/v3、12/v2或更早回退。日常0033保留其原13/v3已加载代码，不重标为当前运行。五项金融扫描仍不在真实或研究专用模式安排；源采集关闭与API/Worker配置错配分开呈现。

`returned`只说明扫描函数返回，可能为未到期、busy或本次采集失败；采集结果以独立核查事实为准。提醒来源与14项扫描组件是不同覆盖集合，不互相充当完成数；页面计数直接来自提醒合同，不手写旧扫描数量。资料核查成功不授予ETF行情研究链、研究、模拟、精确市值或完整TTM权限；0040独立日线另有自己的准入。

## 当前证据与未完成项

2026-10-21新的当前0040自有TEST库已通过[组合链路验收](acceptance-stock-profile-current-chain-20261021.md)：正常research-only Worker新取七证据v2资料及独立日线，另一进程正常未到期重启保留两个收据和计划，随后正常8045 API与1440/1024/390/305四宽真实构建读取，有限用例77.73秒。当前资料PG60项通过；最终非integration后端16075通过、1390未选中，重叠范围不相加。305是工程伴随条件，API精确句柄Kill不称正常lifespan退出。

这证明受控collector生成的新v2批次、独立日线及保存/读取闭环，不证明七份原响应字节独立重放、自然12小时到期、连续/多日恢复或日常0033切换。实施/支付、完整TTM、研究/模拟许可与T24总项保持未完成。以下历史记录及旧失败保持原时点和版本，不被新成功替代。

### 历史阶段证据

前一核查工程阶段后端非集成8,607项通过、1,303项deselected，新自有PG35项通过，包含16项合法哈希旧收据的成功窗口拒绝回归；最终PG回执为`artifacts/stock-profile-refresh-pg-final-20261020.xml`。当时前端全量3,657项通过、3项opt-in跳过，含A→B→A措辞回归及最终35项PG回执跨栈；前端回执为`artifacts/stock-profile-refresh-frontend-full-accepted-20261020.xml`。基金核查PG14项、完整扫描PG1项另行通过，不与35项相加。现场指纹及清理范围见[阶段验收](acceptance-stock-profile-refresh-20261020.md)，不把工程时钟或扫描调用当真实来源成功。

受控8040实际仅执行一次真实`check_once`，结果`SOURCE_REJECTED`；北京时间16:56:50尝试、16:57:08结束、17:11:50下次计划。原收取`2026-10-20T07:04:22.734433Z`（北京时间15:04:22）保持，没有新完整成功批次。先前探针`login/client_transport_rejected`及TCP可达不足以归因远端故障。1440/1024/390视口实际页面宽1425/1009/375，同页展开、重新GET与13项扫描已实看；最终构建的浏览器控制台无warning/error，构建本身仍有主包大小提示，扫描自然180秒过期转待核对。全库指纹与身份前后不变，专用API及自建库已清理、8040无监听，日常原进程保持；这些有限检查不证明持续运行。

随后按用户选择另建0033空库并切换8000/5173与唯一研究Worker，旧0032库原样保留、旧进程停止。新后台17:41正常取得七来源完整批次并持久保存快照、收据与12小时计划，首次来源成功由实际收据证明，不仅是13项v3扫描返回。当前回归为8,624非集成后端、3,675前端及25导航浏览器通过；重复锚点的Chromium红绿证据保留。新库自然到期、重启计划保持、多日恢复仍待验；Q2财报、舍入股本和部分分红限制不变，T24及全产品不标完成。见[分步方案](stock-profile-implementation.md)及[当前运行验收](current-local-start-20261020.md)。
