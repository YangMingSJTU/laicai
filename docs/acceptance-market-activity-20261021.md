# 市场页面读取活动有限验收

## 结论与范围

2026-10-21，市场隐藏边界改为原生 React Activity。切到策略或模拟盘后暂停市场 effects、查询订阅及轮询，返回保留原DOM和局部状态；顶部提醒、当前页和仍有可见观察者的共享目录不暂停。不把隐藏当撤权，不取消已经提交的自选写入。

采用[方案比较](market-activity-plan-20261021.md)中的局部边界，无新依赖、后端改动、迁移或来源权限。语义依据[React官方说明](https://react.dev/reference/react/Activity)。这是读取生命周期修正，不是P95、首屏耗时、持续Worker或完整T19验收；日常0033不升级、重载或切换。

## 修正内容与回归

- `App.tsx`只替换市场子树的隐藏边界，保持real/demo分支、导航及keys。冷开策略、模拟和精确发布链接不发市场专属GET；策略编辑器仍读取共享品种目录。
- 基金资料、股票资料及股票日线三个刷新期限store在读取快照时重新检查单调时钟。隐藏暂停ticker后，首次恢复render就撤下过期状态，不先闪现旧成功。
- 股票成功收据的自动日线同步保留原query／品种／能力上下文去重。取消refetch可能以回退缓存R1“成功”返回，并不代表R2已经读取；只有未提交更新的取消才释放本次尝试，恢复后可重试。普通成功、失败或撤权不无限重试，迟到旧请求不影响新上下文。
- 旧App测试对冷开市场的完整URL改为等待原有规范化完成，预期字段未减少。

新增19项单元回归全部通过，包含原生Activity与真实QueryClient、隐藏后observer归零／signal取消、迟到隔离、60秒轮询、共享目录保留、同搜索DOM和单次已提交PUT，以及三个期限首render和日线同步取消边界。另直接验证隐藏时通过设置控件real→demo→real，市场GET不增、共享目录与策略读取正常，返回恢复读取且无演示价。首次全量4816通过／12条件跳过；新增模式切换后的最终全量4817通过／12条件跳过，155.73秒。跳过不计通过，定向与全量不累加。

初始App红回归确实捕获每个冷开页面的9次隐藏请求。首轮期限用例误用了不合法100ms TTL，不能作为产品缺陷证明；修正为合法60秒后，三项首render红回归才证明旧状态泄漏。股票同步另有真实R1回退红回归。原失败JUnit保留，不重标成功。

## 实际构建页面：封闭离线验收

新严格4174预览运行8项：ETF／个股各1440、1024、390、305四宽，24.47秒，无重试、跳过或失败。API均为明确合成DTO，外网、未知请求、写入、WS及Service Worker拒绝；静态资源实际下载并与当前dist核对。

可见时watchlist读取1→2作为正对照；隐藏后测试时钟快进65秒并触发focus／visibility／online，独立提醒继续读取而市场专属GET为0。返回保留原市场及品种DOM、1年区间、展开、偏好和620px滚动；实际非空画布恢复。此65秒是加速时钟，不是自然等待或真实采集证明。每项保存normal／returned，共16图，均逐张查看；305是工程伴随宽度，不冒称真实320px经典滚动条。

## 正常API：另一次新隔离库联验

证据按层组合，不拼成一条未执行的真实行情全路径：冷开模拟／精确链接、隐藏切模式、取消迟到及PUT主要由单元覆盖；上述8项构建验证ETF／股票市场往返，分类／搜索／自选筛选／完整实验引用另由单元及既有导航回归覆盖。下述4项真实API验证策略页零隐藏行情及停机恢复，没有读取可见真实报价或重新采集来源。

复用正常8046启动与现有隔离脚手架，建立新0040 TEST库并正常迁移，不启动Worker、来源或金融任务。父流程1项通过／91.13秒，内部四宽浏览器4项通过／57.87秒，无重试或跳过。所有实际API GET均continue，无DTO替换、浏览器时钟补丁或代请求。

本轮每项目56个GET、40份原始响应；独立重算市场专属请求均为0，合法裸`/api/v1/instruments`各有3份200正对照。精确发布、筛选、脏草稿同DOM、真实停止原API后失败撤回，以及同库新实例恢复全部保留。16张正常／详情／断线／恢复图逐张复核，无横向溢出。旧[正常服务验收](acceptance-strategy-overview-service-20261021.md)的隐藏行情请求仍属原运行，不重标为零请求。

准备和最终停写后的62表、91项保护、13序列完整指纹字节一致，SHA256为`ef04fc3e5337140b8a5b34904353d83278e9de976f456b987abf7ab7188caad8`。后端源指纹仍为`f6ef459aba880246e8158e44e3a2f0cab4bd57a28d25e2a8d41468d00d2febd1`。

本轮新库`laicai_test_process_e4d4eeb60cf2412eaee56e86242aa93f`／OID1154790由原租约清理。独立复核确认库名／OID与会话缺席、4174／8046无监听，原API完整进程身份及本轮浏览器后代退出。PID数字可能复用，因此按创建时间／可执行文件一起核对，不误停无关新进程。日常库只读身份仍为OID648138／0033／53表，原API、Worker、前端及PostgreSQL身份保持；不据此声称自然变化的业务库全指纹不变。精确句柄Kill不称优雅关闭。

## 证据与复验

- [最终全量前端JUnit](../artifacts/market-activity-frontend-full-final2-20261021.xml)、[包含模式切换的19项定向](../artifacts/market-activity-mode-switch-20261021.xml)、[先前App与期限定向](../artifacts/market-activity-new-final2-20261021.xml)、[股票同步定向](../artifacts/stock-market-activity-final-20261021.xml)；[首次全量](../artifacts/market-activity-frontend-full-final-20261021.xml)保留4816原范围。
- [离线浏览器结果](../artifacts/market-activity-built-20261021T044151Z-3307425165e24f7e9a3102c1554f26df/results.json)、[独立字节及资源复核](../artifacts/market-activity-independent-review-20261021.md)。
- [本轮正常API回执](../artifacts/strategy-overview-service-20261021T044249Z-6aa404e5993e4458aaa7510a92ad8e17/receipt.json)、[真实浏览器结果](../artifacts/strategy-overview-service-20261021T044249Z-6aa404e5993e4458aaa7510a92ad8e17/results.json)、[真实流程JUnit](../artifacts/market-activity-service-final-20261021.xml)。

生产构建、严格E2E类型检查通过。主包961.51kB仍有既有体积警告，Starlette弃用提示未在本项处理。离线浏览器默认8项跳过，须`LAICAI_MARKET_ACTIVITY_E2E=1`及新绝对产物目录；4174必须空闲且不得复用已有服务。正常API沿用[8046入口及私密环境要求](strategy-overview-service-plan-20261021.md)，默认4项浏览器及资源测试跳过。测试只操作本次自有资源，不扩大日常或真实交易权限。

下一切片按[MKT-03最小方案](market-list-summaries-plan-20261021.md)先补市场／自选列表的价格、涨跌基准、单位与独立时点摘要，再补分析标记，不继续扩展通用性能框架。
