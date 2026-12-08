# 盯盘第一批前端与公开发布验收（2026-12-08）

本记录对应[完整优化方案](product-optimization-complete-plan-20261207.md)的 A 批：重整已有行情、价格条件和近期记录的交互。**公网新前端已发布，本机规则页已完成同库受控切换，两端均通过有限四宽实际只读浏览器验收；本机原五分钟采集已自然恢复。** 本记录不是全项目测试、盘中公网候选、多日稳定或整机重启通过记录。

## 1. 本批完成的功能

- 公网与本机都使用紧凑状态区、按标的组织的行情卡和近期记录；具体来源、状态读取、采集与预计下轮放在数据详情。更新页面只重读已保存结果，不触发来源采集。
- 当前有效候选与历史触发记录分开。默认显示最近3条，可显式展开其余已准入记录；原有效期到期后撤回当前意义，记录仍作为历史保留。当前接口最多最近50条，不宣称全日完整。
- 依据在原位置展开，显示原关注方向、穿越方向、阈值、当次采样价、来源时间、发现时间、规则版本与原有效期；不使用今天规则改写旧记录，不拿昨收冒充前一采样价格。
- 条件归到对应标的，当前行情之外的条件仍有“其他已保存条件”入口。公网只读，本机短表单保留独立买卖关注方向与上穿／下穿选择。
- 初次读取、读取失败、确实零规则、全部停用和启用但未触发分别呈现；未确认的标的、条件和记录数量不显示为0。
- 本机 App 以稳定 owner 保存按模式／标的区分的未提交输入；保留 `key={mode}` 的真实卸载与通知隔离。未知命令继续由原命令 store 与 sessionStorage 保存原键和原参数，不把草稿当作命令回执。
- 阅读稳定性只保存记录ID、顺序和展开状态；正文始终来自本次准入响应。新记录可显式更新；读取失败、原记录不在新响应或有效性撤回时，不复活缓存事实。

本批没有新增历史参考价、完整按日复盘、前一采样价格读取、指标分析接口、假复盘导航、登录、外部推送或正式买卖条件。来源仍按原300秒计划采集，页面原60秒读取、候选原180秒与快照330秒语义没有延长。

## 2. 代码与小范围测试

主要入口：

- [公网页面](../frontend/src/public-monitor/PublicMonitor.tsx)、[独立公开样式](../frontend/src/public-monitor/public.css)、[公网专项](../frontend/src/public-monitor/public-monitor.test.tsx)。
- [本机页面](../frontend/src/monitor/MonitorWorkspace.tsx)、[本机读取](../frontend/src/monitor/use-monitor.ts)、[输入草稿类型](../frontend/src/monitor/monitor-drafts.ts)。
- [真实App模式切换回归](../frontend/src/App.monitor-drafts.test.tsx)。它保留真实 App、keyed Workspace、reader、editor 和 command store，仅替换无关设置与市场组件。

| 检查范围 | 本轮结果 | 证明范围 |
| --- | --- | --- |
| 公网 DOM／读取专项 | 16 passed | 未知与失败空态、停用、其他条件、3条展开、原事件解释、候选独立到期、阅读稳定、授权晚返回取消 |
| 本机 monitor 相关专项 | 54 passed，2项原条件 skip | 本机页面、原命令流程、读取期限和相关合同／采样回归；skip不计通过 |
| 真实 App 独立回归 | 2 passed | 四组模式×标的输入／方向往返恢复，原DOM真实卸载；未知POST跨模式保留原键／原参数，显式原GET 404后才同键重试 |
| Node公开合同／浏览器校验器专项 | 52 passed | 封闭合同与验收逻辑的正反例，不替代实际行情或HTTP链 |
| publisher专项 | 52 passed | 发布预检与失败边界，不替代Pages实际构建确认 |
| 前端静态检查与构建 | lint 0，相关ESLint／Prettier及构建0 | 编译和格式边界，不代表所有功能测试通过 |

DOM测试沿用默认2个worker及原期限。上表按各自范围列出，可能包含共享回归，不相加成全项目测试总数。

## 3. 两端实际构建的封闭浏览器回归

入口为 [monitor-stage-a.spec.ts](../frontend/e2e/monitor-stage-a.spec.ts) 与[独立配置](../frontend/playwright.monitor-stage-a.config.ts)。实际加载指定本机／公网构建字节；行情与故障响应由明确的 TEST DTO 封闭提供，未转发到真实API、来源或数据库。此处不是实际公网盘中行情验收。

最终结果：[results.json](../artifacts/monitor-stage-a-20261208-final-6f2c1a71/results.json)，10/10 passed，0 skipped、0 unexpected、0 flaky。8项覆盖两端1440／1024／390／320的条件归属、原依据、折叠、读取失败，另2项覆盖初次未确认与失败数量。保持1个worker、原30秒单项期限、无重试，没有放宽断言或提高期限。

第三轮独立目录 `artifacts/monitor-stage-a-20261208-third-6f2c1a71/` 同为10 passed；最终轮原工具 session31353、chunk `9addbd` 实际exit0，报告约12.4秒。

原 `public-monitor.smoke.spec.ts` 的 v1 合同兼容另跑四宽：配置、正常报价、文档刷新、未配置与非法响应撤价共4项通过，原工具chunk `a8bf67` exit0；原件 `artifacts/public-monitor-stage-a-v1-final-20261208-bc44d651-results.json`。使用独立4186 strict preview、显式TEST origin、1个worker、无重试，未采用已有服务。首次启动遗漏preview所需的三个VITE配置，`PUBLIC_MONITOR_HOST_INVALID`／工具exit1保留于 `artifacts/public-monitor-stage-a-v1-20261208-bc44d651-results.json`；补齐原配置后使用新验收目录，没有放宽校验。

### 失败与未知记录保留

| 轮次 | 原结果 | 后续处理与边界 |
| --- | --- | --- |
| first | `artifacts/monitor-stage-a-20261208-first-6f2c1a71/results.json` 为1 passed／9 failed | 前8项精确定位冲突，第10项等待非成功正文排空而超时。原父工具session29678终态未收，保持unknown，不能从报告推断父退出。 |
| second | `artifacts/monitor-stage-a-20261208-second-6f2c1a71/` 保留；没有可读的完成results | 因同类非成功正文等待被Ctrl-C中断，原工具session15962实际exit1，不标通过。 |
| third／final | 各自10 passed，目录独立 | 修正精确定位与取证等待，不回写旧失败。非成功响应只记已收到状态／响应头层面，`body_collected=false`；不以计划fixture正文或响应头代替实际正文。成功API／资产正文缺失仍拒绝取证。 |

原工具终态汇录位于 `.local/monitor-stage-a-20261208-6f2c1a71e0ca4d0c8e6bb66f5229571c/collected-tool-terminals.json`。它转录实际工具完成结果，不是额外的Popen或Windows Native进程票据。

## 4. 实际公开发布

- Pages：[https://yangmingsjtu.github.io/laicai/](https://yangmingsjtu.github.io/laicai/)。
- API origin：`https://legion2022.tail01ae2e.ts.net`，本次浏览器只读 `/api/v1/monitor`。
- 编译预备回执：`.local/public-pages/0f2ca89da23e4d79a9bccfe7719f94ff/publication.json`，原状态 `built_only`。
- 实际发布回执：`.local/public-pages/bc44d651afad4656a0ea9455a2518deb/publication.json`，commit `b7aec200b71d0f35a821d1bddb62c0cb4ef7289b`。
- 两回执的5个文件及SHA完整一致：HTML、JS、CSS、公开配置和`.nojekyll`；后者是Git发布标记，不要求以HTTP dotfile可读证明部署。
- 发布CLI原工具session76913实际exit0，原manifest状态仍为 `pages_configured_deployment_pending`。没有修改它；随后独立保存的 `.local/monitor-stage-a-20261208-6f2c1a71e0ca4d0c8e6bb66f5229571c/pages-build-confirmed.json` 确认 `status=built` 且commit精确相同，UTC完成时间 `2026-12-07T17:27:12Z`。

本次预检沿用完整生产parser：`intraday-monitor/v2`、300秒采集／60秒读取，准入2个标的、0规则、0提醒。parser SHA `a0a002b0bc270265c0540e60a63a147c3793817fdb95b93a5fe378f067843188`、TypeScript 5.9.3。没有因界面改动改变旧DTO或延长期限。

## 5. 实际公网四宽只读浏览器

原件目录：[public-monitor-stage-a-live-20261208-bc44d651](../artifacts/public-monitor-stage-a-live-20261208-bc44d651/)，核心为 `proof.json` 和 `independent-reopen.json`。

- 北京时间2026-12-08约01:27，实际1440／1024／390／320打开、重新加载、点击更新页面；每宽3个monitor GET，共12个。
- 40份实际成功正文已落盘，并逐一重开核对长度与SHA；其中28份静态正文与此次发布manifest精确一致，12份是实际closed monitor正文。不是计划fixture或补造正文。
- 保留每次请求方法、响应状态／头、TLS信息、实际对端、原正文与hash；请求全为GET，无登录、Cookie／Authorization、规则写入或私有API操作。数据详情按需展开后核对原时钟。
- 真实传输模式为 `normal_browser_transport_observed`，观察到的API peer为 `127.0.0.1:7890`（当前正常代理）。不声称浏览器强制直连某个公网IP，也不把独立TCP证据拼接成浏览器直连证据。
- `body_errors`、`page_errors`、`request_failures` 均为空；四宽均verified。原工具session67080、chunk `174908` 实际exit0；浏览器正常close完成，close后不再连接。
- `proof.json` SHA为 `e4d03ccbce15575df29067edd8b11d148b3e127c837b6f5dd41ce94d2ce461a2`。独立重开记录同时绑定原工具exit0，但不冒充另一套原生进程票据。
- 已审看1440与320实际刷新图；闭合TEST的320表单／预览也已审看。截图用于布局复核，不替代正文和父工具终态。

### 真实数据范围：闭市、0规则、0提醒

实际公开DTO保留 `tencent-local-monitor-v1`，2个证券为 `ETF:SH.510300` 与 `STOCK:SH.600519`。均为 `closed`，`last_price` 和 `previous_close` 均为null，12份实际monitor正文的规则与提醒均为0。这是有效的闭市接通状态，不能称为实际盘中新鲜数字或候选通过。

首份原正文中：

| 字段 | ETF | 股票 |
| --- | --- | --- |
| 原行情时间UTC | 2026-12-07T08:14:39Z | 2026-12-07T08:14:42Z |
| 原接收时间UTC | 2026-12-07T08:18:49.054659Z | 同左 |
| 原报价新鲜截止UTC | 2026-12-07T08:17:39Z | 2026-12-07T08:17:42Z |
| 原快照截止UTC | 2026-12-07T08:24:19.054659Z | 同左 |

上述原报价时钟均未更新为页面读取时间。该份DTO的 `last_success_at=2026-12-07T17:24:28.855689Z`、`next_expected_check_at=2026-12-07T17:29:28.855689Z` 和 `checked_at=2026-12-07T17:27:22.086378Z` 分别保留各自含义；新的闭市检查不使旧报价变新鲜。

### 新后台切换后的再次公开验证

北京时间2026-12-08 02:00，新后台完成原300秒启动冷却后的自然检查。随后在新目录 `artifacts/public-monitor-stage-a-after-cutover-20261208-a25e670e/` 再次执行实际公网1440／1024／390／320打开、重载和更新页面；原工具session16508、chunk `887e53` 实际exit0。40份成功正文全部收取，仍为28份发布静态字节与12份真实closed监控正文，四宽verified、浏览器正常关闭。API使用正常浏览器传输，经当前代理，未宣称固定公网IP直连。

新正文保持原行情时间与闭市空价，`last_success_at` 为上海时间02:00:04.759505，`next_expected_check_at` 为02:05:04.759505，正式规则／提醒仍为0。已审看新1440与320实际刷新截图；这证明新后端保存结果可由原免登录公网页面读取，不证明盘中新鲜价格或非空真实提醒。

同目录 `independent-audit-product-surface.json` 另行离线重开原40份正文与publication，核对长度／SHA、四宽、无写入及正常浏览器关闭；审计SHA `1c22b73b62266fdd73ffc90c94d8f69fde0b10590969e9dce20a471fb4a51a99`。实际API peer为正常代理 `127.0.0.1:7890`。

## 6. 本机正式切换与原件

### 独立 TEST 正常切换已验证

原件为 `C:/Users/40144/.codex/worktrees/monitor-stage-a-static/laicai/.local/static-revision-test-20261208/99663d3386be4d05a214efb2881ed331/`；新私有 TEST root `ae5e6c23784a4c408fe47697b6c869b3`，独立端口2296–2299。原工具session90083实际exit0，原runner Popen／launcher Native／execution Native均0且句柄关闭；`collected-terminal.json` 与事后独立重开 `reopened-audit.json` 分别保留。

原v3→实时捕获前驱→原七进程正常STOP→新静态修订→默认stopped→显式resume→实际HTTP index和5份引用JS／CSS逐字节匹配新normal→原七进程正常STOP及stopped probe通过。两代14个原生退出均0，四端口最终释放，数据库与原件保留；没有注册Task、执行故障注入、操作生产或改D盘后端。

79表仅 `intraday_runtime` 发生预期运行状态变化，其余78表hash及15序列保持；原报价／规则／事件／命令均为空集，不能由此证明非空历史恢复。两代来源journal均保留原300秒首请求冷却，实际上游attempt为0，不能声称取得新行情。stderr仅4条固定INFO诊断，无cleanup/error。独立末审第一次误将可变runtime也要求全量相等，assert1另存 `audit-attempt-1.json`；修正审计范围后另存通过结果，不修改原链或原失败。

执行前driver曾加入日志初始化与准确的诊断状态标签；启动意图、终态和当前原源码SHA均为 `ace077275184a7296823dffac69cc88466d7fb2b24f86714ad279a0404ec8a20`，运行中没有修改。事后源码副本明确标作重开副本，不冒充启动时额外收取的原件。

新增部署实现的313项专项（111原部署／守护、34新静态修订／CLI、168运行／观察）及Ruff、格式、diff检查通过，冻结源指纹 `1091c07f1a183aafd4efc443d519a2a4df575d562b40ee1334cbd87b31bcc3b6`。当前以上只证明隔离实现与有限TEST，正式切换仍以下列实际结果为准。

### 首次未完成与独立续接

首次目录 `.local/monitor-static-production-rollout-20261208/47da050db8194c48886476c4bb8dbc59/d82681de663d4036b007b2ef5454c826/` 原七个服务进程正常STOP为0；随后 `old-task-remove` 返回 `MONITOR_WATCHDOG_TASK_UNCONFIRMED`。父工具session95154、chunk `9045f5` 实际exit1，child Popen／launcher Native／runner Native均3，状态保持unconfirmed。该次没有复制新源码；旧桥当时仍存活。后续观察Task已idle不能证明原失败原因，也不回写原结果。

独立续接原件为 `.local/monitor-static-production-continuation-20261208/09ba9582afe340589d9a2f8f59fa5641/eb7704d913a54f3099e71a1b22bf93c2/`。它重新核验原停止票据、原进程已退出、完整Task XML及当前idle状态，再按原身份退役旧任务和旧桥；没有重复停止原七进程、采用端口占用者或强杀。冻结六文件在旧服务退役后才复制，随后创建新静态修订、显式resume并验证新任务自然启动。

原父工具session86470、chunk `18483e` 实际exit0；Popen／launcher Native／runner Native均0且句柄关闭，五个执行脚本运行前后SHA保持。原结果 `local_cutover_verified_external_https_pending` 保留，外网后续通过记录独立保存，不修改原终态。

### 当前部署绑定

- 新部署 `a25e670e60a8404aa3574518b5673fc7`，seal `cec77d06f3f07c8f387a7dca5be018499fd340d6a56703b4cfe1982b4797b02d`；源码指纹为上方冻结的 `1091c07f…`。
- 新监督 `516deb81cf014578aa0e4f55980ea8de`、generation `3461a54904ac456382119fbc5c7b12c9`、API instance `538a21d7-52c1-416a-ba63-282b340d23cb`。
- 新静态目录 `.local/monitor-stage-a-20261208-6f2c1a71e0ca4d0c8e6bb66f5229571c/normal-candidate-2`；服务端目录hash `3dce02a86cc57e0a540ecf482de75b677ecb6f2f41d74a16b03236aa7e0e6982`。实际HTTP核对全部42份静态文件。浏览器manifest使用独立明确算法，不能直接与此目录hash混比。
- 沿用原数据库 `laicai_monitor_20261207`、原六字段身份、0051 schema及15434／8062／8060／8063端口。79表中只有预期的 `intraday_runtime` 改变，原监控历史与命令前缀保留，另外74张非监控表及15序列保持；正式规则／事件／命令均为0。
- 新只读桥root `3e55771809fa4ccaa26ccdd3c19cbbc4`、run `6b765dc757ee474ba3378ca8694b31bd`，原8064与Funnel443转发不变。桥无数据库或来源连接，不增加采集器。

新epoch `b2afd768bcd34a0cbb7287098a462eaa` 于UTC17:55:00.299081激活，原 `not_before=18:00:00.299081`。冷启动的unavailable响应原样保留，未用页面读取时钟伪造采集；之后02:00:04上海时间的自然检查成功，仍为300秒间隔。

独立只读末审位于该续接目录的 `independent-audit-20261208/result.json`，SHA `37546166209d7113c0d554080ebcd2d0899db53a52c8a72283a1ad38a74d5083`，审计工具chunk `76b5be` 实际exit0。它重开23个原命令正常退出、原七进程与桥两进程正常退出、原106条报价全集、零规则／事件／命令、79表和15序列及42份静态原正文；没有新API、SQL或来源请求。原数据库只有runtime变化，78表保持。

首个自然attempt的原UTC时间为18:00:04.493068，激活至attempt原单调时钟差304.203秒，晚于原冷却截止；其HTTP200、restriction none原记录及完整journal／head／原前缀SHA另存。只以此证明该次自然尝试遵守原预算，不把HTTP200元数据当作新鲜报价或多日稳定证明。

### 本机实际浏览器验收

首轮 `artifacts/monitor-stage-a-local-live-20261208-a25e670e/` 在runtime的200响应正文读取处达到原30秒边界；工具session34501、chunk `23459e` 实际exit1，proof保持unknown，浏览器关闭未确认。此前成功正文保留，缺失的runtime正文不以计划值补造。后续验证必须另用新目录，不修改该失败记录。

根因是验收脚本的浏览器fetch只读取status，没有消费runtime响应正文。原脚本与其冻结副本均保持SHA `71f890f662f7603fb5e36eb745a60ae3b31f1a92a9aed168f083a4dcec2c9886`。新 `verify-local-v2.mjs` 只在该fetch中等待原 `arrayBuffer()`，随后仍独立收取原 `response.body()`、解析、落盘和hash；没有修改产品、放宽断言或增加原30秒边界。v2 SHA `79f5fa87257bf17c5315112a0549cc4f32184ef7c5b3b9547458aec44708483f`，语法、自测及实际action的正文等待／失败拒绝纯回归均通过。

新目录 `artifacts/monitor-stage-a-local-live-v2-20261208-a25e670e/` 实际四宽通过，原工具chunk `1bd347` 实际exit0，耗时约5.36秒；proof的浏览器阶段UTC18:02:25.392–18:02:29.985。68份200正文全部收取，包含44份原本机静态字节、8份实际monitor、4份runtime及12份原system只读接口；没有POST、登录、Cookie或来源请求。四宽稳定绑定同一新API instance、原数据库目标及获准新source指纹，闭市状态和原时钟一致。

在真实页面只填写未提交草稿，验证两标的往返保留独立价格、买卖方向与上／下穿选择，刷新监控不丢草稿；未创建真实规则。四宽无横向溢出，最小可见控件高度44px，已审看1440与320实际刷新截图。浏览器正常close完成且不再连接，错误／拒绝请求集合为空。此结果与首轮unknown分别保存。

同目录 `independent-audit-product-surface.json` 独立重开全部68份正文、获准静态目录、原runtime baseline和冻结source，核对实际本机peer `127.0.0.1:8062`；审计SHA `e6d863cd8630a65b91ae290a75a29449c0b834008a29b4401e7c39289647cf5f`。两份末审明确将工具终态作为转录，不冒充额外Native回执；原v1未知另列，未被新版通过覆盖。

## 7. 明确保留的未验项

- 未在本轮创建真实规则；实际公网仍为0规则／0提醒。规则编辑与候选细节的非空覆盖来自明确的TEST数据和独立App回归。
- 未完成实际交易时段公网新鲜价格、真实公网买卖候选及其到期链；没有以闭市正文或TEST阈值穿越替代。
- 未证明关闭网页／后台标签页的可靠外部送达；浏览器通知仍是显式授权、当前可见页的新鲜有效事件功能。
- 未证明多日持续稳定、整机重启、完整按日复盘、历史参考价格、来源再展示许可或任何策略收益。
- 本轮没有提高原测试期限、改变300／180／330秒政策，亦未因验收困难重放旧quote并刷新其时间。

本记录只覆盖上述有限前端、封闭构建、同库正常切换和两端实际只读浏览器结果；旧失败／中断／未知保留，其他项目能力和验收结论不随本批自动升级。
