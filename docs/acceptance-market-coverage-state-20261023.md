# 同锚行情覆盖状态验收

## 结论与边界

有限模块验收通过。依据[方案](market-coverage-state-plan-20261023.md)和[读取合同](market-coverage-state-contract.md)，交付ETF／股票图表的同响应覆盖状态、完整区间依据原地展开与明确重新读取。不等于完整MKT-04／T19、缺价图层、跨品种比较、性能、多日或日常服务切换。

无新迁移、依赖、Worker、来源IO或金融许可；仍为0040／62表／91保护／13序列。日常0033库与已加载API／Worker不升级、不重启。隔离库正常应用使用TestClient，不是正常监听API到浏览器的网络联验。

## 实现

`coverage.py`共享原日历完成规则；`etf_seals.py`提取并保留完整发布校验。ETF overview／bars在同一RR／READ ONLY事务内核身份、原快照及其水位内原发布证据，不能借较旧正式策略或全局latest背书。股票复用同次原收据重验的batch与日历，投影在fact／receipt外。原价格、MA预热、输入hash、财务修订及许可不改。

强制`market-coverage/v1`绑定完整公共context，或股票snapshot／receipt／ordinal；原日历标签与封存hash分开。完整区间observed／expected须正数相等，缺行只拒绝。`complete`、`later_completed_sessions`、`calendar_unknown`区分封存完整、当前快照未覆盖较晚完成日、日历范围外未知；未知日数／完成日均为null，不外推交易日或补零价格。

修复旧ETF overview误套15:30的问题：真实来源按北京时间17:30，显式fixture才原日历close＋30分钟。fixture的原Bar完成时间不一定就是日历close，不由它反推覆盖边界。期限取60秒／下一完成点／日历次日当地午夜的最早边界。检查不早于原ETF cutoff或股票收据recorded；`all`须返回完整条数与首尾，ready不得空数组。

图表下只增加一行说明；原锚、时点和日历同页展开。接收前单调时钟计入传输耗时，两查询关闭结构共享以保原期限对象；Activity返回首render就重核，不续期旧对象。覆盖过期只撤当前肯定语，保原日期曲线、主价、指数和窗口。错DTO／撤权撤旧曲线与旧依据；缓存命中也重比完整context／provenance。

ETF按钮固定当前context／interval重读；股票按钮明确重读latest，可能取得新收据，事实与覆盖原子绑定。两者均不采集来源。另经正常ASGI红测，补齐原health503及显式坏context409的no-store，状态码和响应体不变。

## 自动回归

| 执行 | 原执行终态 | 结果与原件 |
| --- | --- | --- |
| 后端非integration全量 | 4131／exit0 | [16954通过](../artifacts/market-coverage-backend-full-final-20261023.xml)，1415未选中不计通过；控制台214.59秒／XML214.359秒 |
| 前端完整默认套件 | 88686／exit0 | [6547通过、22条件跳过](../artifacts/market-coverage-frontend-full-final-20261023.xml)，189文件／6569节点；控制台190.24秒／XML188.874908秒 |
| 原始PG响应跨栈解析 | exit0 | [10通过](../artifacts/market-coverage-pg-crossstack-final-20261023.xml)，实际HTTP原字节经生产getters解析，不是新网络读取 |
| 生产构建 | 40281／exit0 | 2538模块、10份dist；原大于500KB警告保留，不宣称性能目标达成 |

后端XML SHA `955a6c1b266bd7a56dfc9068515035791e31f81810e01507863647d5d67500c4`；前端XML SHA `8394dc51c7ba040c5c5b3ba35282a2cc10900e3cb65d456c770963551c7df7ed`；跨栈XML SHA `4d1ac508127f2fcdfb83493731ca48218e13957d6a88ece2ffbcac4c0362b9be`。

[独立节点／生产冻结核对](../artifacts/market-coverage-xml-production-audit-20261023.json)：原后端16912节点仅四个精确UUIDv4动态参数归一后全部保留，新增42＝覆盖38＋PG纯4；原前端6500通过／12跳过节点原样保留，新增47通过及跨栈10条件跳过。PG期间冻结映射中438个生产文件与当前逐件相同；后改三处测试／夹具文件明确单列，不冒称所有文件跨阶段相同。完整Lint／格式、11个Python文件Ruff／格式及diff检查通过。

## 自有PostgreSQL与实际HTTP

原14415／exit0：[原执行目录](../artifacts/market-coverage-pg-final-20261022T181624Z-bbe37ab9de4d42ad9f9233925527b9d4/run-receipt.json)。正常迁移新随机TEST库，正常写者发布完整TEST ETF37→38行与合成股票191／同事实191／新事实192行、收据1→2→3。完成点前1µs／恰到、周末、旧context／旧双锚、错配409、日历到期、撤研究均核验；严格缺行仅作写入拒绝反例。

17次TestClient GET、442693字节原响应逐件SHA；17对完整62表／91保护／13序列快照精确不变。执行guard在每次业务SELECT上实际核RR和READ ONLY，206条保存SQL不含DML、锁或金融业务表读取；内部SHOW返回并未另存为独立SQL结果，不扩大该证据。

[独立原输入审计](../artifacts/market-coverage-pg-independent-review-20261023.md)重验两ETF／三stock原集合，并从原日历独立重建13个coverage。三个public DTO与HTTP7／8／11原体字节一致，overview的calendar_id确对应coverage.sealed_hash而非来源标签。受控读取钟为工程测试；不是新真实来源、真实ETF采集或自然等待17:30。

库`laicai_test_process_7e3398bcfdaf47dc952546c6a6a65669`／OID1184088及会话、原PID41024已独立确认缺席；未强断连接。88原工件审计前后不变，独立审计SHA `379fecdc1d096a93570bcb69890668dd0327d5aa71bb7554323cad96e0f0d5b7`。

## 同构建浏览器

实际1440×900、1024×768、390×844及305×844工程宽；305不称320视口。新8项最终原36570／exit0，旧110项原35738／exit0；零重试、跳过、flaky或runner错误。均沿原严格127.0.0.1:4184 fresh preview／no-reuse及原期限，不回收4174无关占用，不开放外网。

| 套件 | 通过 | 最终目录时间／唯一后缀 | 直接PID |
| --- | --- | --- | --- |
| 新覆盖状态 | 8 | `183214Z-4fbbc56c81ed454594243710268a51e6` | 46208 |
| 原价格指数 | 8 | `182557Z-69e694b2b66745458f77682a85503961` | 49816 |
| 原停牌 | 4 | `182622Z-1bb2a4e14e0d4523aea2189f8a404c3d` | 22784 |
| 原全部区间 | 8 | `182634Z-2eeab9f667d54930abffb6770b8c1335` | 49044 |
| 原局部窗口 | 8 | `182654Z-56c02e2da19f4730b158316aba906718` | 25076 |
| 原股票核心布局 | 10 | `182711Z-4fd80701d960425cb873e43f7df645ee` | 25824 |
| 原基金纵排 | 16 | `182729Z-b647c6b39de94212b3b49b3d52a4a41c` | 42192 |
| 原Activity／导航／阅读 | 56 | `182752Z-fefeef784c09432dba10c0ddb3654e22` | 44540 |

目录位于`artifacts/market-all-range-coverage[-套件]-final-20261022T…`，原回执保存完整路径与SHA。各套按自己的原证据协议区分实际响应体hash、非2xx仅头、资产下载和普通GET日志，不将计划body哈希或普通日志充当响应原体证明。

[独立浏览器审计](../artifacts/market-coverage-browser-independent-review-20261023.md)SHA `d57f2f8c6e77c3dcad99a7c9cd097b2ac04a2e086f968c1d3296d921f22f99ff`：八个最终套的890源文件／10dist映射前后、跨套及当前完全一致，586原工件审计前后不变。新8用时28.431899秒，112实际成功响应体hash、56份实际资产下载、16原PNG；新旧合计1168成功体hash／124非2xx仅头、1160资产下载、230原PNG。220图有原SHA协议，core10只独立核本次摘要与IHDR，不冒充原截图哈希。52份proof含planned／received精确多重集协议；其余61份core／market proof仅有calls协议，不补造响应原体证据。

新项真实原生5秒单调期限，完成日／日历到期采用明确Date-only工程跳日；检查精确一次相应GET、同页展开无GET、原窗口／刻度／报价／React plot身份保持、错锚整bundle拒绝。ECharts可因新数组重建内部canvas，不伪造其指针不变。触屏点击区44px，桌面／平板遵原32px小按钮主题，不更改原CSS或旧期限以凑测试。

16张新状态／展开图均视觉覆盖：已逐张查看通过的182231原16图，最终15图字节一致，仅桌面股票later图变化并已重新查看。原110项另看四张代表图（股票宽／305首屏、基金305首屏、ETF手机原价完整提示），不称全部旧214图均人工看过。新图为封闭合成DTO，不证明来源日历准入。

构建固定：`index-BTiDhxBn.js` SHA `250e25be3555310c546fc5bd8f00c7e6ada01e3c04fb2263c92e836997610291`；`index-C5_9_v_1.css` SHA `ba929d84140528ba11708cfa5b33b181f29d37aaa44fff0eb63250419141e3ef`；`PriceChart-BsyiOWR3.js` SHA `74794b609ba52f8edd5cd610ca9a52e848e9f0fc85c2064ece8a4ab08055ce03`。不因chart chunk名称变化误称PriceChart生产逻辑改变。

## 原失败与收尾

保留真实旧15:30错误红、六个ASGI错误头红；首次前端6545通过／22跳过／2失败是原证据全局locator碰新隐藏详情，现仅精确scope／原封存ID，保原可见性、表格和失败隔离断言。

浏览器三次失败保留：181832新8错误期待ECharts canvas指针不变；182119四通过／四失败错误要求桌面按钮也44px；182317旧index四股票通过／四ETF超时，原因是canonical quote-only夹具更新后closed-route guard仍匹配旧context。分别修新测试或明确夹具准备，不改价格／旧数值断言／期限。另`--list`最初锚定grep未匹配完整title得到0 tests，后明确列8项；列表不计执行通过。

[最终资源核验](../artifacts/market-coverage-resource-final-20261023.json)SHA `13d9ac6fb4182608ffeb18ed46ebab96f10e2339ddf8a261347a7e4e1d163426`：13份owned回执含三失败、两次新8通过、原七套及PG，全Job0／无强制终止／cleanup确认，13直接PID均已缺席。六日常PID／精确UTC起始时刻／路径及5173、8000、15432三监听一致；4174、4184、8046无监听。只核身份与监听，不声称自然运行中的日常业务全指纹静止。

[独立本机复核](../artifacts/market-coverage-resource-independent-20261023.json)于UTC18:35:19–18:35:20再次逐件核7位UTC／100ns ticks、路径、监听和13原回执；SHA `37db144ba674915cf86e031e811c1e3a037e88bc271c1e90cd36c1c7e292b0a3`。无额外HTTP、SQL或进程操作；无监听不等于可bind。

仍待分项：完整缺价图层、分钟线、双品种／跨资产比较、性能目标、多日与日常0040启用。部署继续后置，不以此缩减原PRD验收。
