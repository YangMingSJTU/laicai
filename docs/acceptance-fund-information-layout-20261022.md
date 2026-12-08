# ETF长公告同页版式验收

## 结论与范围

按[技术方案5.43](technical-plan.md#543-etf长公告列表的同页版式)完成有限验收：基金资料在上，收益分配卡独占下一行，长公告不再与短资料共占等宽双列。核心规模、费率、报告期及分配金额、除息日、数量继续常显，详细依据同页展开。最终6199前端通过／12条件跳过，同构建新16及原98浏览器执行项通过，66张最终新／代表图实际逐张复核。

生产仅改`PublishedMarket.tsx`、`CatalogWatchlist.tsx`的两个容器类及`catalog.css`局部规则。正文最多960px，保留原字号、自然页面滚动、DOM顺序、单reader、稳定追加控件和App唯一位置owner。未修改后端、迁移、依赖、来源或金融许可，未切换日常0033；不勾完整UX-03／T19／T24。

## 方案与原构建对照

比较完整纵排卡片与窄资料侧栏；选择前者，避免sticky介入现有位置采样及焦点规则。代价是公告起点后移，1024和手机按序下读，不要求两组摘要硬塞同屏。宽屏卡内的右侧阅读留白是960px限宽，不是旧资料卡占用的半页空列。

[旧构建反例](../artifacts/fund-information-layout-layout-before-20261022T113155Z-d626671adc0046b89ef3685df7d31037/run-receipt.json)固定主JS `index-BGljULAZ.js`／`11e4cad672c835a5b45e9d97f0017fc608ee84128e48ab3c0f7a49c1aad764f2`，CSS `index-DCPLr29K.css`／`19df24774aa2d036b5ee2809323e45072a27f97f244edf3d8b41fd81ffd31b2e`。实际43条已读完，市场根宽1360，两卡各670，公告left730与root.left40相差690；物理全宽断言失败。原命令及Node24480 exit1、Job后代0，无强制终止；3张主动截图、额外失败附件、实际响应和几何保留。

该轮截图以H2滚动，标题会进入固定顶栏后，不能作为标题无遮挡证据；最终仅新测试改为滚动原section，复用既有scroll-margin。未改生产锚点、阈值、期限或旧测试。

## 构建与单元检查

[静态合同红测](../artifacts/fund-information-layout-css-red-final-20261022.xml)4失败／2通过，随后修正新测试的CSS注释解析，不删除选择器断言。[首次全量候选](../artifacts/fund-information-layout-frontend-final-20261022.xml)原72295 exit1，6198通过／1失败／12跳过，唯一失败为已加载的旧解析器；新测试源码曾在该轮运行期间变更，不能称其冻结绿色。失败记录保留，不计入最终通过。

[最终全量](../artifacts/fund-information-layout-frontend-final2-20261022.xml)原29640 exit0：6199通过、12条件跳过，176文件／6211节点，零失败错误；SHA-256 `42e34430663d931ade543829ea317c3c8f02fd6280a878318213d31a676021c7`。旧6205节点多重集全部保留，净增恰6条静态合同，12项skip集合相同。控制台166.40秒与XML170.2596357秒分别记录。[211项定向](../artifacts/fund-information-layout-related-green-20261022.xml)是其重叠子集，不相加；静态合同不证明浏览器几何。

构建原37295 exit0，2532模块／10dist；最终主JS `index-DQyNME_k.js`／`872baf5d76596a48c13911c1f07f46f03102f39ed411ab31aedc07cbc91cc47e`，CSS `index-ZZ_WaPaE.css`／`0a2bc22c5fc66313d384f9d972c428f42ec4591e146cb15d013c0799fe91fc7c`。大包提示仍在，不计性能达标。最终ESLint11117、相关Prettier、新浏览器strict TypeScript及launcher Ruff check／format均exit0；当前shell无`uv`，Ruff使用既有`backend/.venv/Scripts/ruff.exe`，未安装依赖。

## 最终新浏览器验收

[最终16项](../artifacts/fund-information-layout-layout-final-20261022T113713Z-2b2e30db3e91489b8ed0378dce8d1e3c/run-receipt.json)原20813／Node11592 exit0，22.955秒，Job后代0，无强制终止。四流程×1440／1024／390／工程305：正常行情与完整报告、行情未接入、行情503、Activity保留同reader。两独立资料区都读一次，公告20→40→43，切页不重放已读分页；核心及每行金额／公告日／除息日、首尾展开四日期及原文件／指纹分别检查。封闭合成公开DTO经生产getter纯内存校验，不是监听API或真实来源联验。

16个proof与JSON／JUnit终态一致，零skip、retry、flaky、错误；36原PNG字节和尺寸全部核对。224计划对应224实收，220个200使用实收body摘要，4个overview503仅实收头／状态、不冒充错误体摘要；96个资产下载匹配固定dist。16生产文件、8个浏览器源／配置及10dist前后与当前逐项一致。

| 视口宽 | 市场根及两卡宽 | 公告正文宽 |
| ---: | ---: | ---: |
| 1440 | 1360 | 960 |
| 1024 | 968 | 914 |
| 390 | 358 | 320 |
| 305工程 | 273 | 235 |

24组几何均为单列、公告在资料之后，无整页横溢或列表内滚。完整`999.12345678 元 / 份`保持原15px行金额字号。305仅工程伴随，不重标为真实320设备。

[首候选14通过／2失败](../artifacts/fund-information-layout-layout-final-20261022T113431Z-edaf9fae389240939363df4dd2f141cd/run-receipt.json)原25842／Node35088 exit1，Job0，保留不改标：新测试误将股票302px固定图高套到ETF手机。原ETF规则为≤639px高255、其余302；仅据原样式修正新测试模型，precision不变，没有改产品图高、旧测试或35秒期限。

## 原交互回归

原35003整体exit0，原spec／config未编辑，实际JSON／JUnit各单次执行，全零skip、retry、flaky、错误；三套direct poll与cleanup wait均0、Job后代0，均未请求强制终止。

| 回归 | 实际数 | 原始回执 |
| --- | ---: | --- |
| ETF固定批次与阅读连续性 | 32 | [receipt](../artifacts/fund-information-layout-fund-reading-final-20261022T113817Z-aae253ec541443e584ebc730c1899d33/run-receipt.json) |
| 市场Activity及阅读恢复 | 56 | [receipt](../artifacts/fund-information-layout-market-final-20261022T113918Z-4925b64d2f5648e9b027157e44edf214/run-receipt.json) |
| 股票核心区五宽 | 10 | [receipt](../artifacts/fund-information-layout-core-final-20261022T114333Z-3109560d00c241519a598f88da97b01c/run-receipt.json) |

新旧正式浏览器共114执行项，不合并红测或失败候选。各套16生产源、8浏览器源／配置和10dist跨套与当前一致；固定合成数据不继承历史真实来源、API或Worker结论。

## 视觉与资源

实际目视66张：新36全部（root桌面9、A平板9、C手机／305共18），旧ETF16、市场ETF返回4、股票核心10。原回归生成64＋112＋10＝186原图，市场另有96附件副本；新旧222原图并非全部目视。未见新增横向裁金额、日期或证据遮挡。报告完整来源、部分错误正文与长列表多数行仍在镜头外；43条及请求次数靠原断言和记录，不从文件名推定。503重试图实际展示接纳40条后的状态，不称其显示完整错误正文。

1440定位资料后的图可见两张摘要；1024资料卡约432px高，公告摘要数值需继续下读。默认顶部ETF图表并非全图首屏，本单元不冒充ETF核心区全面优化。原市场returned图也不证明ETF全部导航无遮挡。

独立只读核验在11:46:05.8426945Z、root在11:46:52.2411678Z确认：六个本轮direct PID均退出、4174无监听；[原始基线](../artifacts/fund-information-layout-resource-baseline-20261022.json)与[最终记录](../artifacts/fund-information-layout-resource-final-20261022.json)的六日常PID、native UTC七位启动时间及exe逐字段一致，127.0.0.1:8000／5173／15432归属不变。未向日常服务发送HTTP／SQL或启停其进程，不声明自然运行的业务库全指纹静止。

本模块结案，接续七类明确的被动展开开态；完整UX-03、真实运行、来源许可、TTM、自然到期／多日及T19／T24仍独立推进。
