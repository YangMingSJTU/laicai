# 正常模拟实验 v8：实现与分层验收记录

本记录截至2026-10-25当前证据截点。**自然FULL发现的调度竞态已修复，定向、实际PG、最新全量回归及修复后的有限自然FULL链均通过：双方原订单已确认，实际重启后未重复记账。** 个人0045→0046迁移和research-only本机启动也已确认，真实金融来源许可仍未开放；完整模块及T18／T19总验收不能据此提前关闭。原[实施方案](forward-simulation-v8-plan-20261025.md)中的计划与本记录的实际结果应分开阅读。

## 本轮产品行为

- 模拟盘增加同页创建入口：选择精确冻结发布、填写名称／完整十进制资金、核对条件、展开规则并明确确认。币种、手数、tick、费用、滑点与执行机会由服务端冻结，客户端不能提交任意规则、价格、数量、时钟或批准标志。
- 新建原子创建策略账户和隐藏的独立买入持有基准，状态均为`created`／“尚未启用”。两账户同币种、资本、发布与执行配置；创建时零订单、零执行窗口，基准不偷跑。
- 显式启用重新核对当前来源与机会，在同一原子边界注册策略窗口和基准唯一首单。创建与计划时点分别保存；基准不参与策略决策，后续不因策略暂停而重建首单。
- 网络失败、5xx或不可信成功正文保留原请求、原key和输入；按原key核对提交结果，不能换key或选择列表最新账户冒充原结果。保存后进入响应中的精确账户。
- 真实与TEST全程按账户／绑定的预期模式核验。新执行需要当前能力及独立来源政策；暂停、停止、历史读取和已有订单确认不借缺少新来源把用户封死。

## 当前 ABI、迁移与来源边界

| 项目 | 当前合同／行为 |
| --- | --- |
| 正常结构 | `0046_forward_simulation`；新自有库观测69表、106保护、13序列，另有2个v8身份／配对验证函数 |
| 账户 ABI | 环境合同`forward-account/v8`；绑定必含名称、`data_mode`、`initial_state`及冻结`subject={id,venue,currency,timezone,data_mode}`；重放从原初态开始 |
| 配对与计划 | `benchmark-pair/v2`冻结待启用配对定义；`benchmark-plan/v2`另存`planned_at`，不回写`created_at`；原配对双方及首条提交须完整验证 |
| 创建协议 | `simulation-creation-check/v1`、服务端配置`daily-next-open-eod/v1`；`POST /api/v1/simulations/creation-check`只读核对，`POST /api/v1/simulations`明确创建，`GET /api/v1/simulations/creation-commands/{key}?scope=…&release_id=…`只读核原key |
| 开盘依据 | fixture仍是原`fixture-open/v1`含义；real独立使用`simulation-open-evidence/v2`／receipt v2，必须有精确服务端批准，不能把fixture改名 |
| 后台与来源 | 创建、恢复、决策、确认、公司行动、估值、比较及其来源事件／提醒均传原mode和instrument；实际数据库、catalog身份、币种及新来源冻结时区分别核验 |

0046扩展账户／开盘／行动的模式约束，并正常更新来源上下文、配对与比较触发器；没有关闭不可变保护或改旧迁移字节。旧v7绑定、旧收据、报告和原验收记录不重标为v8，也不提供旧服务兼容分支。源码环境不符仍拒绝，不靠复用旧实验库通过。

真实readiness、开盘、行动、估值／比较的provider与金融批准默认仍空；`capabilities.simulation`也不是来源批准的替代品。展示日线、现金比例、私有方向研究或H1受限回测均不自动获得真实模拟许可。当前510300还存在15:00交易收盘与17:30来源完成时点的接合、完整行动／支付和独立用途等缺口，见[只读差距审查](../artifacts/forward-v8-real-provider-gap-audit-20261025.md)。

## 五类金融 scanner 的实际调度修正

`corporate_action`、`account_valuation`、`account_comparison`、`decision_window`、`order_confirmation`的**后台调用记录**改为`shared`。full模式在正常数据库也会调用这些producer；research-only仍按显式五key集合跳过，五个producer零调用。`fixture_database`只分类实际数据库，不再当作金融调度许可。

metadata编码与版本仍为v5，15项覆盖、60秒扫描、180秒新鲜度及原预算不变。新记录使用`worker_scan.v5.shared.<key>`；旧fixture keys保留，但缺少新key只能显示missing，不能借旧green冒充当前调用。共享扫描返回不证明开户、订单、来源或业务成功，各job仍执行原mode／来源审批。

旧不可变scan incident按其原binding和item scope核验：仅这五key保留原fixture历史分支，不能重贴shared；当前Scans DTO仍要求五项shared。research-only跳过在两个viewer一致，其他shared／prediction不扩大跳过类别。后端定向1195项、前端对应351项通过，分别保留[后端增量](../artifacts/forward-v8-financial-scanner-final-20261025.json)与[前端冻结目录](../artifacts/simulation-v8-frontend-shared-scans-freeze-20261025.json)，不相加为端到端证明。

## 已有实际 PostgreSQL 验证

下列均使用各自新建、归属已核的TEST库和当前0046，不连接个人库；分别保存原migration／pytest／native退出。回执均为`passed`且`cleanup_confirmed=true`，原PG smart stop及PG原生退出0。批次存在语义重叠，不能简单相加为不同功能数量。

| 独立批次 | 实际结果 | 原件 |
| --- | --- | --- |
| v8生命周期 | 5项，0失败；2026-10-25 10:46:17.431139—10:46:24.124746 UTC，pytest／native均0 | [receipt](../.local/test-forward-v8-431629b8136040a4ae2f16ed05f03981/receipt.json)、[XML](../.local/test-forward-v8-431629b8136040a4ae2f16ed05f03981/integration.xml) |
| dispatch存储／诊断 | 48项，0失败；11:06:00.463695—11:06:28.518818 UTC，pytest／native均0 | [receipt](../.local/test-forward-v8-666b999c1ac342eb97197d13c72b8e31/receipt.json)、[XML](../.local/test-forward-v8-666b999c1ac342eb97197d13c72b8e31/integration.xml) |
| benchmark服务／读取／存储／来源 | 4文件122项，0失败；11:32:51.853856—11:33:38.420519 UTC，pytest／native均0 | [receipt](../.local/test-forward-v8-74d773ec954943b6b7ef2da150a50eed/receipt.json)、[XML](../.local/test-forward-v8-74d773ec954943b6b7ef2da150a50eed/integration.xml) |
| 生命周期／账户／恢复／确认 | 4文件101项，0失败；11:53:39.599957—11:56:18.713353 UTC，pytest／native均0 | [receipt](../.local/test-forward-v8-1b87c86efd17450f8d057f461497055e/receipt.json)、[XML](../.local/test-forward-v8-1b87c86efd17450f8d057f461497055e/integration.xml) |
| 公司行动／估值服务／估值审计 | 3文件80项，0失败；11:56:40.742102—11:59:12.156952 UTC，pytest／native均0 | [receipt](../.local/test-forward-v8-02174890e711462c9761eda6ffedd3b4/receipt.json)、[XML](../.local/test-forward-v8-02174890e711462c9761eda6ffedd3b4/integration.xml) |
| 比较服务 | 19项，0失败；11:59:56.846458—12:03:39.317251 UTC，pytest／native均0 | [receipt](../.local/test-forward-v8-76f5ca23b4c6423cbb7cdb4327c64268/receipt.json)、[XML](../.local/test-forward-v8-76f5ca23b4c6423cbb7cdb4327c64268/integration.xml) |

5项生命周期覆盖正常创建双created空账户、来源撤回后原key读取、明确启用时策略窗口与唯一基准首单原子登记、缺基准来源时双方及任务均不变，以及正常HTTP提交后读取已提交的原配对／命令。它不是自然等待或真实市场许可正例。

48项中，缺不可变receipt的raw `no_trade`明确由数据库拒绝，不能直接标成已完成决策；合法terminal／后继窗口继续验证。伪calendar本就被0039原保护拒绝，另保独立读取层负控；伪identifier在合法时间基线上仍由原reader核验。未关闭trigger，未把提前失败冒充目标防线。

另一次八文件运行的[XML](../.local/test-forward-v8-8ca1ace21bb640fbbe716e044806ad65/integration.xml)记载**200项、0失败／错误／跳过，551.550秒**，但父runner采用原420秒预算，超时后[receipt](../.local/test-forward-v8-8ca1ace21bb640fbbe716e044806ad65/receipt.json)保持`unknown`，原integration exit／native exit未确认。**该批不能登记为正式通过**，也不抬高预算或用后来完整XML回填父终态。其自有PG后来独立smart stop已确认，原数据库／数据保留；上表小分组是新实例、原时限内的新执行。

更早迁移／raw fixture失败和未知原件也保留。后续新空库通过或独立正常停止均不改旧status，不能用单个清理动作证明整个未知run已通过。

## 前序自然链：setup与原FULL失败

[ff0801…回执](../.local/test-forward-v8-natural-ff0801eca6b84b0f95079f02210d1068/receipt.json)外层`passed`的明确范围是“normal API/Worker setup only”；内层为`setup_verified`、`natural_window=false`，不是FULL通过。

该次11:28:00.086716—11:29:28.438048 UTC保存6份实际TCP正文、6330字节和3份原始阶段记录，验证正常main经TEST bootstrap启动、创建／显式启用和原scanner调用；API／Worker按原控制票据合作停止，原句柄退出及PG smart stop0，清理确认。`normal_powershell_start=false`，不能写成完整正式PS启动验收。

初始21条热身来源明确为**历史合成TEST发布／独立审批输入**，不称自然历史采集。账户创建和后续阶段使用实际时钟；合成日历不是交易所时段。原30分钟delay、15分钟cutoff、60秒scanner保留。该setup终态不能证明自然正式窗口、注册观察→策略原订单提交、实际next-close之后的receipt、同一原订单确认或后续行动／估值／比较；修复后的新FULL证据在后文独立记录，不由setup升级结论。

12:03首次FULL尝试`6d91885a…`因验收器错误地要求旧策略实例GET提供`nosniff`而提前中断，原业务响应200、正文与响应头均保留。原API合作停止并双native退出0，父结果仍unknown；PG随后独立smart stop，库与原记录保留。只删除不属于该GET合同的验收断言，没有改生产响应或补写通过。随后`fc343200…`新自有库于12:06:12 UTC重新启动，实际等到原12:38:20.757618 UTC窗口。

该FULL于12:53:23.710922 UTC因策略单未在原窗口内生成而中断，原[receipt](../.local/test-forward-v8-natural-fc34320081ca469f9f7250f0c7d6a025/receipt.json)保持unknown。独立RR／READ ONLY[诊断原件](../.local/test-forward-v8-natural-fc34320081ca469f9f7250f0c7d6a025/separate-readonly-diagnostic-e86a3498576b42848ae689997555487b.json)确认：正式观察任务于12:38:29.706153 UTC成功，但决策窗口已在12:38:29.042297 UTC先检查到缺观察；原15分钟defer将下一检查排到窗口截止12:53:20.757618 UTC。这是生产调度的可见性竞态，不是缺少正式输入；没有手工补单、缩短旧时限或把该批标通过，也没有本批EOD确认／重启证据。

两阶段原API／Worker均已合作停止，原Popen、native及实际server／worker句柄各退出0；原PG随后独立smart stop，未知库和数据保留。这些停止证据不把业务失败改为成功。修复方向是只在原“缺正式观察”状态看到精确匹配的新可见formal后重新核验，保留原60秒扫描、15分钟失败重试、窗口截止及锁内完整准入；修复与新实例验收另记。

该新实例在正常API页面人工观察到精确TEST账户、资金、基准首单及下一窗口；未拦截API或写入页面数据。单一实际视口观察和截图不替代四宽正常链，也不证明尚未发生的订单确认。

## 四宽构建页面：闭合DTO范围

本轮[四宽原receipt](../artifacts/forward-v8-creation-browser-a919b52ffe664401a67057da175d9df6/receipt.json)于11:39:41.583378—11:40:03.560799 UTC通过：1440／1024／390／320，原runner exit0、descendants确认。使用自有24186预览及独立`artifacts/simulation-v8-dist`，没有收养5173或个人API。

四个场景为核对与规则展开、created账户、未知原操作、真实条件阻断；每宽4张，共16张PNG，检查完整金额、显式尚未启用、原key核对和控件布局。full-page图不代表全部内容同时处于一个viewport。

[停止后原正文独立审计28da…](../artifacts/forward-v8-creation-browser-a919b52ffe664401a67057da175d9df6/original-body-audit-28da3c6bdcda4e26ba2c50be16a4cd70.json)于11:42:48.328959 UTC重开全部**300个实际响应正文**：140个闭合合成API响应、160个真实构建资产正文，共20,196,488字节；原proof与16PNG摘要相符。API内容是明确fixture DTO，HTML／JS／CSS等资产为实际HTTP收到的构建字节。该结果证明UI交互和传输采证，不证明正常API／PG／Worker联合链、真实金融批准或个人服务切换。

## 正常API到四宽页面：启用后账本读取

另于12:31完成[正常TCP四宽实例](../artifacts/forward-v8-normal-browser-ffb32f0152364ccc9772cb647830657e/receipt.json)：绑定正在等待的`fc343200…`原API双native、28058 listener、0046源码与原账户，不启动或停止API／Worker。浏览器只刷新账户、刷新独立基准并展开计划，没有执行创建、启用、订单或ACK；所有同源API直接访问正常服务，未使用fixture响应或`fulfill`。

四宽1440／1024／390／320均通过，原Windows作业退出0且子进程闭合。保存**108份实际正文、5,100,808字节**，其中68份正常API正文、40份实际资产响应（10个不同构建文件）；31文件构建目录初终摘要保持。每宽账户／基准读取次数依次`1/1 → 2/2 → 2/3`，验证共享读取及两个明确刷新；策略r1仍零订单，基准原800份订单仍accepted、冻结100000，不能称已成交。

主线程[独立原件审计](../artifacts/forward-v8-normal-browser-ffb32f0152364ccc9772cb647830657e/root-original-audit-168b0aff080441839d3fbe6eaedbf34e.json)重开全部正文、8PNG和原执行记录。四张core视口图的完整资金均已目视复核；基准长图的0／800、预算、原提交／开闭时点和零费用清楚。每宽相关1个账户／2个基准读取或展开控件至少44px，文字无横向越界。基准full-page图中的固定顶栏覆盖了局部顶部内容，**不作基准全段无遮挡或全部首屏可见的结论**；原冻结资金另由实际JSON与几何核对。

该有限链证明正常API读取同一TEST账本到构建页面；不证明真实市场、金融许可、未来自然提交／确认／重启。API和Worker由自然链继续持有，本浏览器仅清理自己的Node／Chromium。

## 正式观察可见后的精确唤醒修复

修复只针对`waiting_input + REGISTERED_FORMAL_OBSERVATION_REQUIRED`：同一冻结身份、发布、模式与原决策日的valid formal已提交可见时，原60秒扫描可重新选中；账户锁内重新核验该条件，随后仍走原完整来源／版本／账户／资金与截止检查。原15分钟重试值、next-check记录和窗口截止均不改。普通due路径不增加新身份筛选；坏formal被完整准入拒绝并转blocked后，不再借该特例提前重试。

候选在相关EXISTS内完整匹配后才取原最多50项，无前100条不匹配遮挡。SQL仅以系统`pg_timezone_names`的合法名称计算日期，锁内以相同冻结五项身份重新核对；不根据generated／recorded与last-check的时间大小猜事务可见性。

- 定向144项通过；新自有[实际PG58项](../.local/test-forward-v8-682253a182584562b8c27de1463765df/receipt.json)包含原48与新10，原pytest／native退出0，69表／106保护／13序列保持并清理确认。新项覆盖完整提交、未提交→commit后可见、早于上次检查的观察时钟、101条无匹配前缀、坏时区与正常候选并存、其他发布／状态／截止及来源撤回。它们是明确合成机制时钟，不是自然重试或并发双提交证明。
- 首次修后全量保留24933通过／1失败：新私有诊断码未纳入测试的精确库存。仅补`(decision_jobs.py, formal_for_window)`私有码清单与原码拒绝／固定别名负控，未改生产或0039；340项相关回归通过。新库一次独立RR／READ ONLY SQL也确认原码与未知控制码均投影为`DECISION_REASON_UNRECOGNIZED`，不证明错误分支或提醒投递已发生。
- 随后最新后端全量原退出0，24935通过／5条件跳过／1510未选中，见[新日志](../artifacts/forward-v8-backend-wakeup-final-20261025.log)和[新XML](../artifacts/forward-v8-backend-wakeup-final-20261025.xml)。原失败不改标；[验证更新](../artifacts/forward-v8-wakeup-validation-update-20261025.json)另存完成状态。
- 新自然实例`0a64b538…`于13:15启动，保持源码指纹`f81d4d544fdd96df021020b2cd2000d2fc04cbc53c5fcf0f5e7e5057d1722c08`；完整原终态及停止后审计现已通过，见下一节。

修复版本的[正常四宽读取](../artifacts/forward-v8-normal-browser-wakeup-bf93f51b7c7446d4a888edc9ac3b8dde/receipt.json)另以该新实例通过：原69556运行器退出0、子进程闭合，108实际正文／5,100,808字节及12张PNG重开复核。新增四张基准头部视口图，三项原金额／单位完整位于顶栏下和视口内，刷新实际hit通过；解决前批长图局部遮挡的取证不足。本浏览器采证时策略零单、基准800份accepted，不能将这些截图称为成交后UI证据；后续自然提交／成交／重启另由下节的原阶段与正常HTTP证明。前端31资产和原8870项／26跳过全量未改动。

## 修复后自然FULL：原单确认与实际重启

新自有[原receipt](../.local/test-forward-v8-natural-0a64b53865fa4626ae77c04a7d5acb11/receipt.json)于13:15:11.498178—14:19:46.416098 UTC完成，外层及内层均为`passed`，父runner原退出0。正常API／Worker main经明确TEST bootstrap运行，初始21条历史热身发布仍为合成TEST输入；原30分钟正式观察延迟、15分钟失败重试和60秒扫描均保留。`normal_powershell_start=false`，不称正式PS启动验收。

原决策收盘13:17:17.304998 UTC，正式发布最早13:47:17.304998 UTC。正常Worker在原窗口内形成策略原700份订单；独立基准保留启用时原800份首单，没有以第二条订单替换。实际等到原开盘14:17:17.304998 UTC及收盘14:18:17.304998 UTC之后，登记对应开盘依据，再由确认Worker处理双方原单，成交代理价均为122：

| 原账户 | 原订单／最终版本 | 持仓 | 成本 | 累计费用 | 现金／冻结 |
| --- | --- | --- | --- | --- | --- |
| 策略`bccf354d…` | `f13ff29f…`；r3 | 700 | 85485.4 | 85.4 | 14514.6／0 |
| 基准`0e7a68c2…` | `4a129297…`；r2 | 800 | 97697.6 | 97.6 | 2302.4／0 |

随后实际停止确认Worker并启动另一原票据Worker，按原扫描节奏再等65秒；完整金融快照不变，双方仍各一条原订单，没有重复成交、费用或记账。正常TCP最终账户／基准GET核对原账户、原订单、版本、状态hash、现金、费用、持仓及成交量；另按原创建key读取结果。该最终HTTP不是四宽成交后浏览器展示。

[停止后独立原件审计](../.local/test-forward-v8-natural-0a64b53865fa4626ae77c04a7d5acb11/root-original-audit-17ac687898d34363b4fcf736d2500c0f.json)重开10份原阶段、9份实际HTTP正文共14,875字节和封源清单。各阶段原API／Worker的Popen、launcher及实际进程native退出均0；只删除本次归属已核TEST库，PG smart stop及原native退出0，`cleanup_confirmed=true`。原69表／106保护／13序列及2个v8函数核验保持，原PG日志未记录deadlock。

这是一次有限合成TEST自然等待链。提交后Worker先按计划停止，收盘后登记依据再启动确认Worker，**不证明缺receipt时持续运行的自动重试**。没有非空公司行动、估值／比较、真实交易所时段、真实市场批准、恢复备份、跨日或多日稳定证据。父采样器按角色次序取得配对快照，未来独立v2验收器应先按账户ID排序预锁，不能改写本次已封源helper或原记录；该改进建议不将未发生的deadlock写成失败。

## 全量与静态状态

- 唤醒修复前后端封源非集成全量原退出0：**24915 passed、5 skipped、1500 deselected**，534.49秒；[原日志](../artifacts/forward-v8-backend-sealed-20261025.log)、[XML](../artifacts/forward-v8-backend-sealed-20261025.xml)。修复后最新24935／5／1510与其独立原退出见上一节，不把未选中项计为通过。
- 最新前端全量原退出0：**8870 passed、26 skipped**，263文件、328.92秒，使用原默认双worker及原测试时限；[原日志](../artifacts/forward-v8-frontend-sealed-20261025.log)、[XML](../artifacts/forward-v8-frontend-sealed-20261025.xml)。此前8845／26和shared-scans专项351各自保留，不相加。
- 首轮后端全量24742通过／59失败及中间候选均按原[失败XML](../artifacts/forward-v8-backend-full-20261025.xml)保留；fresh TEST适配、raw fixture和mode接线修复的后续green不回写首轮。
- 相关生产／测试已冻结；Ruff、格式及diff结果分见各冻结目录。本文只新增文档，不触库、进程、源码、审批或个人运行配置。

## 个人本机0045→0046切换

有限自然链和两类浏览器原件通过后，独立v2启动器于14:30:27.939027—14:31:08.727107 UTC完成切换，原父运行器退出0，[原status](../.local/current-20261025-71267d8631e04352bff09962033d3ae5/forward-v8-runtime-f91c5f554ed4415daa993b44bdc3e246/status.json)为`active`。旧Worker和API均按原票据合作停止，各自原launcher及实际进程的已持有native句柄退出0，未使用Kill。

停止写者后保存3,213,878字节的私有PG custom备份，`pg_restore --list`与摘要通过；[备份记录](../.local/current-20261025-71267d8631e04352bff09962033d3ae5/forward-v8-runtime-f91c5f554ed4415daa993b44bdc3e246/backup.json)明确`verification=toc_only`、`restore_tested=false`，不称恢复演练。正常迁移CLI及其native退出0；同一六项数据库身份、69表／106保护／13序列保持，逐表正文hash仅`alembic_version`变化，账户仍为空。旧30项资产归档后，将已核31项构建资产切到本机页面目录。

正常PS启动的API为8000／`0046_forward_simulation`／源码`f81d4d…`，新实例`e8bd381d-86fe-4286-bf9a-6d1d31018ff5`；独立新Worker为`2668410c-0ba9-465b-b18c-9ed75dae705d`，保持`research_only=true`及`platform,research`队列。准备、runtime／listener及Worker presence的检查结果分存原[API ready](../.local/current-20261025-71267d8631e04352bff09962033d3ae5/forward-v8-runtime-f91c5f554ed4415daa993b44bdc3e246/api-ready.json)、[Worker ready](../.local/current-20261025-71267d8631e04352bff09962033d3ae5/forward-v8-runtime-f91c5f554ed4415daa993b44bdc3e246/worker-ready.json)；活动指针最后发布。该切换不开放full金融Worker、真实模拟或公网部署；独立页面复核与持续运行另记。

此前`160ca5b4…`尝试因版本探测审计标签`pg_dump-version`不符合脚本自有标签格式而在preflight停止，原status保留unknown；尚未启动版本工具、停止服务或迁移。v2仅将该版本探测标签规范为连字符，实际工具路径、严格标签规则、原身份／备份／停止／期限检查保持；原已封源helper字节不改，新一次执行独立通过，不能回填旧结果。

## 仍待完成

1. 个人迁移及research-only启动已独立记录；当前页面复核、持续运行和备份实际恢复各需自己的证据，不能由启动或TOC检查推断。
2. 本记录的正常API到四宽启用后只读范围保持；当前0048正常浏览器创建／明确启用、丢响应原键核对及无重复记账已另行完成[独立有限验收](acceptance-normal-browser-creation-enable-20261027.md)。该新链未启动Worker，后续成交与持续处理仍按各自原件验收。
3. 独立解决真实金融provider／来源用途及时间语义缺口。当前real-capable代码不等于已准入真实510300执行。
4. 长期持续运行、跨日稳定、非空行动／估值／比较和完整T15／T17／T18／T19仍需各自实际证据；本记录不勾总项。
