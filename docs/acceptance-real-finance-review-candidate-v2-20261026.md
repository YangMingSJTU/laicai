# 金融来源待审候选 v2：精确日历收据有限验收

## 结论与范围

本轮正常源链及独立原件审计已通过，状态为 `finite_real_candidate_v2_chain_verified`。独立新建的 TEST 数据库在 `0047_calendar_receipts` 上完成两次正常 metadata 采集、一次正常 `--once --research-only` Worker、固定一次正常市场读取上下文、两次精确导出，以及中间的错配拒绝。正常入口产生真实行情与日历原件，数据库的 TEST 所有权标记没有把来源改称 synthetic。

本轮只补齐候选内的精确日历收据证据，输出仍是 `candidate_only`。不是金融批准、实际开盘执行、formal 正式发布、多日运行、API/UI 验收或完整 T15/T20。

- 原父运行：`d9ada5 / session26330 → 37bf96`，终态 exit `0`。
- 私有原件：`.local/test-real-finance-candidate-v2-5bc74a4960b74def8f4c2879b9777797/`。
- 实际窗口：`2026-10-25T21:51:23.233839Z` 至 `21:52:20.493681Z`，即北京时间 10 月 26 日 05:51–05:52。
- 执行源码：`7a0e47d2b95b4a0d46b210deb4d015b593571bb311034af47806b95f52d58c1b`。日常 API/Worker 没有在本轮重启，仍为另次 [0047 启动记录](local-current0047-runtime-20261026.md) 的 loaded `be5b94bd…`，不是本轮 `7a0e47d2…` 执行代码。
- 首次调用因相对 `--inputs` 被参数边界静态拒绝，原终态 `3e367b`、exit `2`，未创建资源；随后显式绝对路径的新调用构成本轮有效实际链，不改写前次结果。

## 实际原件与时钟

固定品种 `XSHG:510300`，193 根日线覆盖 `2026-01-05` 至 `2026-10-23`。正常 Worker 生成一个 DataSnapshot 和一个 `initialization / neutral` 观察；保留该原类型，没有提升为 formal，也没有改变原 60 秒扫描或 15 分钟重试规则。

| 引用 | 精确原值 |
| --- | --- |
| 候选 ID / candidate SHA256 | `f64def6c07ab1f72e0bc45a205f797f2458c97fa2bd7e08ff3ccb00036128d0d` |
| 固定快照 | `e8b6292aa28dc504129a566de9b42c801d3b7996a6d798897e4701074985fcc8` |
| 原发布 ID | `0bdad45559b71ba16c9a1c55b3a1abc7702753a9e41bd16610289f6cb696e58f` |
| 第一收据 | `04dff4204afaf20e541ae903beec63f6d45d0d774ae76ae43e066b421f23ee24` |
| 第一 CalendarSnapshot | `048450e059080579aab62d21837b26a3dd4d36c8875f46d57566d85808e8d698` |
| 第二收据 | `4a80c4e67499a414ead8324b9816a8fc57a2a94cbd9a1599829b5451773fae3e` |
| 第二 CalendarSnapshot | `7bef0a1a0e8e0948c249cf088e1c7403a1ab81673f2798d127f266c092ad4737` |

两次 SDK 解码 stdout 均为实际保留的 19,142 字节，SHA256 均为 `60a03ba7540ee82687372d8f5c89b5e201222a19d3417ddfa4b0d54af0d875ff`；包含 1 条 basic 和 365 个日历日，构成 242 个交易时段。相同响应内容没有抹平两次采集的原时钟和独立收据身份。

| UTC 原时钟 | 第一采集 | 第二采集 |
| --- | --- | --- |
| 父进程 request_started_at | `21:51:30.777821` | `21:51:53.849414` |
| 完整 received_at | `21:51:45.011332` | `21:52:03.335095` |
| 数据库 registered_at | `21:51:45.073598` | `21:52:03.516290` |

上述日期均为 `2026-10-25`。`registered_at` 是数据库插入时钟，不是 commit 时间，也不自动证明历史 cutoff 时已可获得该收据。末根行情实际收盘为 `2026-10-23T07:00:00Z`，来源规则完成为当日 `09:30:00Z`；原接收、候选 available_at 与快照 cutoff 均为 `2026-10-25T21:51:50.398054Z`，原观察时钟为 `21:51:50.405099Z`。读取和写文件时间另存 `receipt.json`，没有刷新这些源时钟或候选 ID。

## 精确导出、拒绝与隔离

正常 `history_session → registered_instrument → load_view → public_view` 只冻结一次上下文，其水位为 `1`，始终绑定第一快照、第一收据和原发布。第二次 metadata 采集后仍按原配对导出；`review-a`、`review-b` 的 `candidate.json` 与 `review.md` 逐字相同。candidate 为 411,875 字节，MD 为 3,656 字节，每组加 868 字节的文件收据共 **416,399 字节**，低于聚合 16 MiB 上限。两份操作收据只有五个读取/写入时钟字段不同。

日历经过完整十列准入和封存重算后核对 typed 事实；嵌套 `calendar.evidence.as_of` 的原 JSONB `Z` 与候选 `+00:00` 是同一 UTC 时点的表示归一。这里不声称整个 CalendarSnapshot JSONB 与候选逐字相同；SDK stdout 原字节、收据 payload 原字串与时钟保持精确。

第一快照配第二收据的正常 CLI 返回原 Popen/native 双 exit `1`、stdout 空、74 字节静态 `unconfirmed` stderr，且未创建输出目录。这里证明独立已知错配下的闭合拒绝，不从通用错误推断内部原因或 pool 清理结果。

八份完整数据库快照保留 70 表、108 个保护触发器、13 个 sequence 状态与六字段数据库身份。第一采集仅改变 Instrument 登记及新增一个 CalendarSnapshot/receipt；第二采集仅各新增一个 CalendarSnapshot/receipt。完整 Instrument 原行文本均已保存，可重演字段差量。Worker 允许正常行情、研究和队列运营变化，同时核对原 20 张金融相关表、完整 Instrument、Calendar/receipt 与结构不变。市场读取、两次导出和错配拒绝前后，全部表、结构与 sequence 状态精确不变；不把 Worker 前后误称全库不变。

共 13 个原命令：12 个 Popen/native 双 exit `0`，错配命令双 exit `1`，13 次 native CloseHandle BOOL 全部确认。最终无其它 client session，拥有的 PostgreSQL 经正常 smart stop，原 Popen/native 均为 `0`、15432 监听释放。TEST 数据库和私有原件保留，`database_removed=false`；未使用日常库、日常服务、Kill 或失败自动清理。

私有三文件仍采用正常 writer 的独占创建、fsync、原文件身份与重开校验；外部验收另跨两次导出重开并比对实际文件 ID/字节。创建瞬间身份来自封存 writer 的运行断言，不冒充外部独立重演的创建时刻。

## 独立 PostgreSQL 边界补充验收

另次新建的隔离集群实际运行了两项原 PG 测试，原父运行 `8ee82c / session90440 → 698df0`、exit `0`，状态为 `two_owned_pg_boundaries_verified`。私有原件位于 `.local/test-packet-calendar-pg-22cfc2279bec4c2698e65cd097e9fddd/`；实际窗口为 `2026-10-25T22:22:42.551716Z` 至 `22:23:08.599487Z`。JUnit 记录 **2 passed、0 failed、0 errors、0 skipped**，不再把这两项仅视为默认跳过的定义。

- [空库拒绝原件](../artifacts/real-finance-packet-calendar-pg-aa10a546eba14b69b5a2bcabb108e900/scope.json)：正常 reader 在空库中拒绝返回 candidate；未插入真实品种事实。
- [只读事务拒写原件](../artifacts/real-finance-packet-calendar-pg-d9c8048020274f97b351131714ff5c11/read-only-denial.json)：正常 reader 的事务内，实际零行 `UPDATE` 被 PostgreSQL 以 SQLSTATE `25006` 拒绝。

两个原 case 文件夹均保留 `initial-catalog.json`、`final-catalog.json` 和 `cleanup.json`。各自前后完整目录精确相等，均为当前 `0047_calendar_receipts` 的 **70 表、108 个保护触发器、13 个 sequence**；独立 admin 的完整目录也保持不变。集群前后数据库库存只有 admin、`postgres`、`template0`、`template1` 四库，name/OID/owner/marker 精确相同，且两次均无其它 client session。逐子库的身份核验与清理属于原 lease fixture 的运行断言；外部库存只证明前后没有新增数据库残留，不冒充逐子库外部观测。

本次独立运行共 5 个原命令，Popen/native 均为双 exit `0`，5 次 native CloseHandle BOOL 全部确认；PostgreSQL 正常 smart stop，原服务进程双 exit `0`。admin 数据库 `laicai_test_real_finance_packet_admin` 与已停止的数据目录保留。没有启动 API、Worker 或来源采集器，没有发起来源采集，也未触及日常服务。这是空库和事务只读边界验收，与上文真实来源链的 13 个命令分开统计，不证明新的真实来源正例或金融批准。

[独立 driver 封存与离线验证](../artifacts/packet-calendar-pg-driver-frozen-20261026.json)保留 31 项纯测试及默认/help 无资源入口检查；[实际原件独审](../artifacts/packet-calendar-pg-independent-actual-audit-20261026.json)原 `8ecd0d / session3904 → d49394`、exit `0`，重开 471 个稳定原件，核对 417 个执行依赖、4 个工具、5 命令双退出、原 bootstrap、JUnit、两份目录/拒绝/清理记录和集群库存。审计 SHA256 为 `1ad9229f5b81ca69bab2bdfec631a085efb50243a05afb9bd406ac0012357f70`。

## 验证依据与剩余限制

- [封存验收 driver 与纯测试清单](../artifacts/real-finance-candidate-v2-driver-files-frozen-20261026.json)：96 项纯测试，A/D 分别完成协议、领域与 native/收尾独审；纯测试与本次实际源链分开。
- [完整后端验证](../artifacts/packet-v2-backend-full-validation-20261026.json)：原 `d5fdfb / session98986 → e104ac0`，25,639 passed、5 skipped、1,519 deselected，372.96 秒；1,153 个源码/测试文件首尾封存相同。它不把跳过的 PG 项当实际通过。
- [独立实际原件审计](../artifacts/t15-candidate-v2-independent-actual-audit-20261026.json)：原 `94664 → e63ca0`、exit `0`；重开 516 个原件，含 412 个执行源码/依赖、13 命令/26 实际流、13 次 native BOOL 关闭和八份完整目录快照。SHA256 `bb5500ef630c9aaec6d020162f54f216cc8a4cd18f32ae1061acb84a975110ba`。
- [独立实际语义审计](../artifacts/real-finance-candidate-v2-semantic-audit-355824c4a72842a586ee0d5e8d97bc31.json)：原 `8da8ca`、exit `0`；重开 41 个原件，核对第一精确收据、原时钟、typed Calendar seal、五个导出时钟差异及错配拒绝范围。SHA256 `d506d36230c765ee3b9f477a9704bcd017a7557fc3251711f49b065174c1812b`。

审计脚本自身的断言/表示纠正保留在审计记录中，不当作产品失败，也不倒改原运行结果。上述独立 PG 补充验收不计入真实来源链统计，完整后端运行中的默认跳过结果也不倒改为通过。私有包不复制逐行价格至公开文档。

证据级别是 `sdk_decoded_stdout_json`，包含 SDK stdout 原字节，不是上游 wire 原帧。行情 RawResponse 仍 `not_loaded_or_located`，行情回执仍仅原 bar `received_at`，公开材料仍仅引用 hash、没有在本轮重开。实际来源操作为两次正常 metadata collect 加一次正常 Worker 的行情访问，不宣称对应上游网络请求总数。

仍保留五项 blocker：`OPENING_SESSION_EVIDENCE_NOT_ESTABLISHED`、`ACTUAL_OPENING_PRICE_AND_AVAILABILITY_NOT_ESTABLISHED`、`CORPORATE_ACTION_ASOF_COVERAGE_NOT_ESTABLISHED`、`EXECUTION_RULES_NOT_REVIEWED`、`FINANCIAL_USE_REQUIRES_INDEPENDENT_EXACT_PAYLOAD_REVIEW`。输出保持私有工程待审用途，不授予金融用途或业务衍生导出。旧 [v1 实际验收](acceptance-real-finance-review-packet-20261026.md) 及原候选文件/ID继续作为历史原件保留，不回填、重标或转写为 v2。
