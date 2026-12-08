# 监控时差容错与历史报价有限验收（2026-12-08）

本轮处理盘中“行情不可用”的两类机制：原严格来源时钟准入拒绝领先本机数秒的报价，以及每300秒采集、每60秒读页面与330秒快照截止错位后的读取空窗。**正式0052／v3已受控切换，新前端已发布；冷却后的首个自然来源采集成功，两端历史报价与新快照模式分别通过实际四宽读取。** 代码、封闭合同、隔离PG和构建页面的TEST验证分别记录，不冒充真实盘中行情；本轮没有正式买卖条件或新候选。

## 1. 本轮行为

- 新写入策略允许来源行情时间最多领先本机原接收时间60秒，保留来源与接收两个原时间，不把来源时间改成现在。超过60秒仍拒绝；旧v1／v2合同、旧事实的严格时钟策略与旧事件期限不变。
- 新监控DTO为`intraday-monitor/v3`，时间策略为`five-minute-snapshot-skew60/v1`，声明`max_future_skew_seconds:60`。原五分钟采集和一分钟读取分开；这不是五分钟K线或实时连续行情。
- 新事实的候选截止严格为`min(原行情时间, 原接收时间)+180秒`；快照仍受原接收／成功批次的330秒固定截止约束。允许时差不延长这两个期限。新事件的`triggered_at`仍为原事实接收时间，不是精确市场突破时刻。
- 来源异常、快照到期或休市时，当前`last_price`／`previous_close`保持null。仅服务端本次成功准入响应内的`last_known_quote`可作为独立历史参考，标注“历史报价 · 当前未更新”、原因、原行情与原采集时间；不据此展示当前涨跌、价位距离或有效候选。
- 历史参考只属于当前配置的同一来源。明确拒绝、无效数据、关闭／换源、撤权或事实校验失败不能复活历史价。读取失败或HTTP403会撤下本页的旧响应；浏览器缓存不提供替代事实。
- 本机与公网页面在原可读快照到期时增加一次受界只读核对，新增请求最长10秒；原60秒读取计划不变。相同来源／成功批次／截止身份只补读一次，已有读取在途时复用；隐藏、卸载、失败和晚返回保持取消边界，不取消另一观察者的读取。该GET不触发来源采集，也不循环重试。

前端仍兼容原v1／v2响应。Node验收CLI的`--require-v2`继续只接受v2，新增`--require-v3`只接受v3；二者同时指定拒绝。publisher按明确的实际合同选择完整生产parser，不以顶层v3策略放宽旧事件。

前端时钟边界使用原UTC小数部分构造100ns `BigInt`比较，未用`Date.parse`截断微秒后的差值放行。冻结parser（SHA`b802d209…`）另经实际离线Node核对：恰好60秒准入，所有相关行情时间同步改为60秒＋1µs后拒绝；该检查为内存合成DTO，不是新来源采集。

## 2. 实现与验证入口

| 范围 | 文件／入口 | 本轮结果与限制 |
| --- | --- | --- |
| 前端合同、原时钟、历史参考、期限补读及两端DOM | `monitor-contract.ts`、`monitor-reading.ts`、`monitor-expiry-recheck.ts`、两端reader与页面；新增`monitor-clock-skew.test.tsx` | 新专项15项；与原监控、采样、命令和公网专项组合9文件81 passed。沿用默认2个worker及原期限，不是全项目前端回归。 |
| 后端模型到生产前端parser | `monitor-clock-skew-crossstack.test.ts`，显式`LAICAI_MONITOR_CLOCK_SKEW_SAMPLES` | 实际读取后端模型导出的fresh／expired／clock-failure／denied四份原JSON，解码后与原值全等；计入上述81项。固定TEST身份与时钟，非HTTP／SQL／实盘证据。 |
| Node公开合同与验收器 | `test_public_monitor_contract.mjs`、`test_public_monitor_live_browser.mjs`、`test_public_monitor_v3.mjs` | 60 passed；覆盖精确v2／v3选择、60秒边界、原180秒事件期限、历史价与拒绝撤回等封闭正反例。 |
| publisher预检 | `test_publish_monitor_pages.py`、`test_publish_monitor_admission.py` | 54 passed；实际子进程调用完整生产parser。测试通过不替代Pages构建或上线后的API核对。 |
| 后端时间策略与新结构 | `.local/intraday-clock-freeze-20261208/freeze.json`所封存后端文件与独立PG原件 | 该原件登记188项纯回归、最终新自有PG 23项与原工具／Native退出0；实际SQL数据仍是合成TEST事实，不是本轮上游行情。 |
| 平台版本预期 | `api-runtime.ts`及两份相关测试，由根节点维护 | 根节点报告78项通过；期望结构同步为`0052_intraday_clock_skew`，避免新API被旧设置页误报不匹配。 |
| 静态检查与构建 | 相关ESLint／Prettier、TypeScript、publisher Ruff、`git diff --check` | 本人负责范围均为0；根节点最终普通构建`normal-final-v2`为0，公网独立包已构建。生产使用哪份包须由交付清单与实际字节闭合。 |

以上范围有重叠，不相加为全项目总数。隔离PG原件同时保留首次准备遗漏与后续实现错误的未知结果，另用新实例完成最终轮，不回写旧失败。

### 已保留的前端失败

首次组合回归为79 passed／2 failed，原工具session53223实际exit1。失败是采样用例原请求计数只容许一次，而新增330秒补读应使该窗口恰为两次。随后仅将计数改为精确2（原60秒轮询一次＋新截止核对一次），保留240／330秒报价显示与原180秒候选撤回断言及期限，再完整重跑9文件81 passed，原工具session6942实际exit0。

最终Node60项、publisher54项分别实际exit0；它们不覆盖正式来源或部署。未知与失败不因后来通过而更名。

## 3. 指定构建的封闭浏览器

根节点新增独立[`monitor-clock-skew.spec.ts`](../frontend/e2e/monitor-clock-skew.spec.ts)与[配置](../frontend/playwright.monitor-clock-skew.config.ts)，沿用原30秒单项期限、1个worker、0重试，加载明确构建字节，只有封闭TEST响应，不访问实际来源／数据库或创建规则。

- 两端1440／1024／390／320共8项，覆盖来源领先4.4秒、候选原180秒自然截止、来源时钟失败后的独立历史价、HTTP403撤回；[最终报告](../artifacts/clock-skew-final-20261208/results.json)为8 expected／0 unexpected／0 skipped／0 flaky。
- 平台0052预期同步后重建普通包；[最终普通包四宽报告](../artifacts/clock-skew-normal-schema-final-v2-20261208/results.json)为4 expected／0 unexpected／0 skipped／0 flaky。公网先前通过的4项保持各自原构建范围。
- [原A批交互回归](../artifacts/clock-skew-stage-a-regression-20261208/results.json)10项通过，保留条件归属、原依据、3条展开、未知／失败数量与读取撤回边界。
- 根节点已查看公网320历史图、本机1440正常图等实际构建截图。封闭截图可证明本次布局和受控响应交互，不能证明真实报价、实际公网盘中新鲜度或真实候选。

## 4. 隔离完整部署链与原未知记录

最终部署实现冻结原件为`.local/schema-relay-upgrade-20261208/f92782a791624118a5aec810524bf07d/freeze.json`，SHA`255eba2ef6c63044a173e88d9c07af4979cbc0205c4a0a77e8ef98f471259c35`；新后端source为`bab31d304a8369c944c447da34d82b7748aa1d49801f443c2977ecc1394e7b12`。原件登记本轮Supervisor／schema CLI相关102项及真实cadence限制3项退出0；此前366项较广回归、53项结构专项与PG约束离线重放各保原范围，不相加为本轮全项目总数。

最终独立TEST目录`.local/schema-upgrade-owned-test-20261208/2c0fd37e7fec4f5b967ee9022d628ef7/`完整链已通过：

- 原工具session59463、chunk`19850b`实际退出0；`collected-terminal.json` SHA为`947d0e56f723bb922386453dda863c866544236eae14555fe9899d100b719d8d`，独立重开`reopened-audit.json` SHA为`9d2b58838c748a543fda4e2a17ccf0b3a2d472be17af1b6062674b012f287976`。
- 原0051代和新0052代分别正常STOP；每代7个原Native实际退出0，Popen／解释器原退出0与句柄关闭另有各自parent-result／stop原件，不由stdout结束推断。四端口释放，TEST数据库保留；未修改Task或生产。
- 原六DB身份保持；79表中只有`alembic_version`与`intraday_runtime`改变，15个序列保持。原129项触发器精确不变；0052结构变更、原dump与TOC各有原字节／SHA。这不是备份restore测试，也没有非空规则／候选历史恢复范围。
- 两次activation分别保至少300秒截止，完整journal前缀保持、共2条activation／0条attempt；没有上游请求、行情或时钟注入。
- old／new各实际保存monitor／runtime／本机空public共6份HTTP正文，并重开核对每份长度与SHA。新v3生产parser准入的监控为0标的／0规则／0提醒的`unavailable`状态；这是冷却期部署／读取证据，不能称真实数字、盘中新鲜度、桥TCP或UI通过。

本文编写者另只读重开上述6份正文、2份终态原件、两代各7个Native记录与最终freeze，离线记录为`.local/clock-skew-delivery-20261208/test-deployment-independent-doc-audit.json`。该步骤没有新HTTP、SQL、进程、Task或来源操作；原工具exit0明确标为所有者工具终态转录，不冒充新的原生进程观察。

两次业务兼容未知保持各自事实，不能合称同一次失败，也不被最终新TEST通过覆盖：

| 原TEST目录 | 原问题与已证范围 | 保留边界 |
| --- | --- | --- |
| `db93e4ada09e4055a6543e30007df463`（TEST根`90ad981…`） | 0052 SQL、备份与after-schema已完成；PG将`60 seconds`规范成`00:01:00`，完整结构guard误拒。迁移原目录`dcb334e3c6be4ad6bcd71eac5453b7ec`及独立cleanup原0／关闭保留。 | 原结果`unconfirmed`；没有新deployment或新代启动，旧7个进程已正常停止。窄修复比较完整表达式，不放宽60秒策略。 |
| `a46076fef1f64e6f870e0988a025742b`（TEST根`4066…`） | 独立迁移`88b3227a2e2e4f9a9bd6861ac386105b`成功，新deployment准备／准入成功；Supervisor在启动前仍走legacy `run_id`分支，KeyError导致整链拒绝，另有离线复现原件。 | 整链`unconfirmed`；没有新host／PG／relay，markers／端口空，原迁移成功不升级为整链通过。 |

两轮原parent工具退出1／phase退出2分别保留，source均0，数据库及原件未删除。更早`c45ae657…`仅为验收器缺helper import，TEST未创建、没有PG或来源启动，也保留其独立未知范围。

## 5. 已完成公开发布与正式受控切换

公网新前端已在原v2 API仍运行时兼容发布。实际publisher工具session53529、chunk`2b466e`退出0；原回执`.local/public-pages/7a9ba82127d948c8a05018431d2d1a43/publication.json`的SHA为`b984d13adaec83a34584f4590006b8e1341f816e9a658b32b0dae53d621001ef`，commit为`f0e66e5dc0204e4412b1a0c34b9a7f9385ada8ab`。原manifest仍为`pages_configured_deployment_pending`，没有回写；随后保存的`.local/clock-skew-delivery-20261208/pages-build-check-1.json`实际GitHub API响应确认`built`且commit精确一致，完成UTC时间`2026-12-08T02:19:11Z`。5个发布文件与已测试的`a4afadcb210041bbb786604c0fc3404a`独立构建包完全相同。

发布预检当时接收的是原v2、2标的／0规则／0提醒、`unavailable`状态；它证明完整合同可准入，不代表行情已修复。上述两处兼容问题修复后，独立新TEST完整通过，随后执行正式受控切换。

正式runner目录为`.local/schema-production-rollout-20261208/40c556d4f38a41ebaf271156307f2eec/aa98d51fc1ed4147925fffc3a06cf3b0/`。原父工具session12766、chunk`95969d`实际退出0；parent-result记录原Popen、launcher和runner Native退出0、句柄关闭，前后5份编排源码完全相同。独立251项原件审核`independent-audit-fbd9e391616747b28ce8fbcb05f173a6.json`状态为`saved_production_cutover_originals_verified`，SHA为`c627434e81cb3f8b212a7bb0b27f64d050ef3899390c1410965202ea3ebf2a90`。

- 旧主后台7个原Native与旧桥2个原Native正常STOP／退出0；原Task退役后才安装57份批准文件。迁移／配置／新桥核对使用新子进程，不用旧模块执行新结构业务。
- 新deployment为`aad0a9be09ef495c866f55771df17b12`，seal为`87c8426f9390f895182e8caf9d069df4bac14c5be192762ff0b36e0c4c165dd4`，新source为`bab31d…`；普通API实例为`ee192051-a710-4612-8d92-f740f12d80dd`。原六DB身份、79表／15序列与129项保护边界经独立原件核验；报价新增列另行投影检查，原不可变事实不改写。
- 迁移保存557281字节dump与74039字节TOC，未执行restore；不能写成备份恢复验证。新7个原Native、两项PT1M watchdog任务、新桥0052／v3及42份普通构建字节完成有限启动核验。
- 冷却时点原journal共527条前缀保留，新activation为第528条；原`recorded_at=2026-12-08T02:34:07.851866Z`、`not_before=2026-12-08T02:39:07.851866Z`，当时新epoch 0 attempt。它证明该时点来源预算保守继承，不是后来仍0次或来源成功证明。
- 原本机空public app继续数据库与来源配置为None；对外共享数据由独立只读桥读取正常本机API，本轮未改变Funnel地址或另加采集器。

| 项目 | 本记录当前状态 | 正式结果必须绑定的原件 |
| --- | --- | --- |
| 公网静态发布 | publisher实际0，Pages built且commit一致；5文件与测试包相同 | 上述publication原回执与独立`pages-build-check-1.json`，原状态分别保留 |
| 正式后端0052／v3切换 | 有限受控切换通过，原parent与Native／原件审核闭合 | 上述runner、原父终态、独立251项原件审核；不包含多日或新来源成功 |
| 300秒预算与自然采集 | 冷却与首个自然采集通过；后续普通周期另验 | 原持久attempt／restriction、冷却及实际新来源时钟；不以GET刷新或新进程ready代替采集成功 |
| 本机四宽真实只读 | 历史报价与新快照两模式分别通过 | 两个`clock-skew-local-*`目录，固定8062／plain、0052、新source、原DB／access及同一新API instance |
| 公网四宽真实只读 | 历史报价与新快照两模式分别通过 | 两个`clock-skew-public-*`目录，实际发布字节、真实v3正文、匿名GET与正常代理peer；无pin证明 |

本机检查器只允许固定document／声明assets／monitor／runtime和原系统只读GET，保留30秒整体验收期限。显式选择`snapshot`、`closed`或`history`，不为了通过把失败改称新鲜；0规则／0提醒是正式空状态，不自动生成正式买卖条件。runtime浏览器fetch先实际消费`arrayBuffer`，取证仍独立读取`response.body`并保存，成功正文缺失即未知；非成功只登记实收状态／响应头、`body_collected=false`，不补造正文。

新版公开验收使用`normal-browser`时，只报告各实际响应的peer，`forced_public_ip=null`。旧CLI仍要求`--public-ip`参数；该值在普通传输模式下仅为历史路由参考，不是本次DNS、直接TCP或浏览器公网pin证据，不附旧TCP原件冒充新证据。

## 6. 实际本机与公网历史报价四宽

两端于UTC约`02:36:21`开始，用实际运行的0052／v3 API与本次发布资产，分别验证1440／1024／390／320。未route注入、未读取relay／来源、未写规则；本机只填写条件草稿并往返标的、更新页面，不提交。

| 原件 | 实收成功正文 | 静态与API分项 | 原终态 |
| --- | --- | --- | --- |
| [本机历史模式](../artifacts/clock-skew-local-history-20261208/proof.json) | 68份，全部重开长度／SHA | 44份实际静态响应逐字节匹配42文件封存包；8份monitor、4份runtime、12份原系统GET | 原工具chunk`5ade63` exit0；四宽verified，正常browser.close且已断开 |
| [公网历史模式](../artifacts/clock-skew-public-history-20261208/proof.json) | 40份，全部重开长度／SHA | 28份实际HTML／JS／CSS／配置响应逐字节匹配publication；12份monitor | 原工具session63308／chunk`f1471e` exit0；四宽verified，正常browser.close且已断开 |

两份proof及108份成功正文已由本文编写者离线独立重开，所有monitor再次经过原生产v3 parser，0规则／0提醒、同源历史与null current分别核对。两端目录新增`independent-audit-product-surface.json`：本机SHA`cbc6e7619555b9fa17f5a7d3d43324f2f5f392903f0a08cc042a05512d56996f`；公网SHA`97a70a9c1a30aa70734e7978b83d3f8b4762ce43c349d1710a1e2a1e50aca04b`。原工具终态标为所有者转录，不冒充另一套Windows Native票据。

本机4份原runtime均为同一新实例`ee192051…`，schema为0052、source精确等于最终批准manifest-v3；DB／access等于原538a21d7实例的baseline。保存的原manifest-v3 SHA为`3ca6a079328dc4e521665b8b68c41558b1cd886f90f275adf1101b36fc3c1795`，原runtime-before与三份plain设置源码逐字节一致。各宽无横溢出，可见控件最小高度44px。

本次实际仍处新代冷却，状态为`unavailable`／`INTRADAY_SOURCE_UNAVAILABLE`。两个标的原报价均为历史参考，当前`last_price`／`previous_close`为null：

| 标的 | 历史价格原字符串 | 原行情时间UTC | 原接收时间UTC |
| --- | --- | --- | --- |
| ETF:SH.510300 | `4.063` | `2026-12-08T01:10:13Z` | `2026-12-08T01:10:30.287974Z` |
| STOCK:SH.600519 | `1532.88` | `2026-12-08T01:10:06Z` | `2026-12-08T01:10:30.287974Z` |

原旧事实为`strict-source-clock/v1`，没有重标新策略或刷新为页面读取时间；原180／330秒早已过去，仅独立历史价可以显示。页面标注“历史报价 · 当前未更新”，没有当前涨跌／候选意义，不能把本轮历史模式算成新来源采集成功。

公网仅真实匿名GET monitor，精确ACAO为Pages origin，无Cookie／Authorization／credentials；实际观察为正常本地代理`127.0.0.1:7890`，`forced_public_ip=null`。没有附旧TCP证据，不称新DNS或浏览器直连公网pin。根节点已查看公网320初始图与本机1440初始图，历史标签清楚；原proof／成功正文为主要证据。

C worktree目录是原件；根节点已按原名逐文件SHA镜像至D的`artifacts`，使本文相对链接可用。新增独审文件由根节点另行补拷，未覆盖任何旧proof、失败或未知原件。

## 7. 首个自然来源成功与实际快照四宽

首轮自然来源独立审核原件为`.local/source-clock-live-audit-20261208/35e6297a6f844f7da0b4832b9b601692/final-audit.json`，SHA为`418d03c6947d8a87e8c2d8dd1842c7f96ad30281258c8a2f8fe4a15778578992`，状态为`first_natural_success_verified`，原审核工具chunk`2d2aca`实际exit0。本次没有由审核器直接请求上游或改时钟／阈值。

- 原来源attempt上海时间`10:39:12.121057`，不早于既定冷却截止`10:39:07.851866`；activation原单调间隔304.266秒，与前一实际attempt间隔516.281秒。完整journal chain／原前缀保持；记录当时本epoch为1次真实attempt。
- 腾讯原HTTP200接收时间`10:39:12.286987`，正常应用接收批次时间`10:39:12.401736`，各自保留原义。原88字段GB18030正文（SHA`c55d51797ef93b84c56af960fd45881589754484473032f1f792b202c83ee53f`）到`intraday-quotes/v2`批次再到实际`intraday-monitor/v3`正文，原名称／小数字符串／时钟全等，不把HTTP接收时间与应用接收时间混为一个事件。
- ETF真实来源时间领先应用接收时间0.598264秒，新60秒策略实际被用到；股票来源时间落后0.401736秒。原来源时钟没有改成now。两次较早cold观察保留原`unavailable`／0 attempt，不称来源失败或成功；它们不被本次新结果覆盖。

新快照实际浏览器在上海约10:39:52开始，仍是原API实例`ee192051…`与批准source`bab31d…`；每宽初次打开／更新，本机另核runtime及草稿，公网另作独立document reload，共两端各4个宽度：

| 原件 | 实收成功正文与静态匹配 | 原工具终态与结束 |
| --- | --- | --- |
| [本机快照模式](../artifacts/clock-skew-local-snapshot-20261208/proof.json) | 68份：44静态＋8 monitor＋4 runtime＋12系统；所有字节／SHA重开，静态精确匹配原42文件包 | 原工具chunk`e10473`实际exit0；4宽verified，browser.close完成并断开 |
| [公网快照模式](../artifacts/clock-skew-public-snapshot-20261208/proof.json) | 40份：28静态＋12 monitor；精确匹配原publication及完整v3 parser | 原工具session85221／chunk`d35c33`实际exit0；4宽verified，browser.close完成并断开 |

新目录内分别新增`independent-audit-product-surface.json`：本机SHA`cc247c4f67a74c02024e54c61151a790b26f1c2a79a329f88885ce9135ec5346`；公网SHA`af2854858bcc7947931ab759d68a1ec9bbc1f8713bf2e82474a2fb8c29e11027`。本文编写者再次只读重开全部108份成功正文和两份proof，核原runtime／manifest-v3／全部静态SHA与完整生产parser，无新HTTP／SQL／来源或进程操作。

实际两标的原值与截止如下，均为UTC：

| 字段 | ETF:SH.510300 | STOCK:SH.600519 |
| --- | --- | --- |
| 当前价格／来源昨收原字符串 | `4.072`／`4.063` | `1514.01`／`1532.88` |
| 行情时间 | `02:39:13Z` | `02:39:12Z` |
| 应用原接收时间 | `02:39:12.401736Z` | `02:39:12.401736Z` |
| 原180秒fresh截止 | `02:42:12.401736Z`（以较早接收时钟起算） | `02:42:12Z`（以较早行情时钟起算） |
| 原330秒快照截止 | `02:44:42.401736Z` | `02:44:42.401736Z` |

原`last_success_at`为`02:39:12.401736Z`，`next_expected_check_at`为`02:44:12.401736Z`；预计下轮不代表已成功。20份实际monitor正文的两标的在各自记录的浏览器结束时仍在原180秒内，价为正的小数字符串、`availability=snapshot`，规则／提醒均为0；不据此声称已触发真实候选。页面显示+0.22%／-1.23%，根节点已查看公网320初始图与本机1440初始图，新价格／涨跌清楚，无横向溢出。

公网仍是正常浏览器代理传输，实际peer`127.0.0.1:7890`；没有新DNS、独立直连TCP或pin主张。历史与快照两阶段合计216份实际成功正文各保目录／时点，不把同一来源批次的多次GET当成多次采集；本轮仅证明首个自然来源成功及其实际页面读取。

## 8. 尚未覆盖

本轮不新增复盘／分析接口、指标策略、下单或外部通知；不证明下一普通采集周期、所有异常自动恢复、多日稳定、OS重启、持续校时、自然午休／开盘恢复或真实公网候选。正式0规则／0提醒是已知空状态，不代替维护者制定买卖条件。原上穿／ETF下穿与同库恢复记录仍各保原范围，来源免费可读也不代表匿名再展示许可已获核实。

60秒仅为明确的新来源时钟准入界限，不是网络超时、服务SLA或对未来行情的预测；180秒候选与330秒快照继续从原事实计时，页面读取不续命。
