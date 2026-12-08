# 股票窄屏导航可视性验收

## 范围与状态

按[技术方案5.42](technical-plan.md#542-窄屏股票图表定位后的导航可视性)完成有限验收：图表程序定位或原生锚点定位后，五项页内导航完整位于顶栏下，640px过渡顶栏及未核长标签不再横溢。最终前端6193通过／12条件跳过，同构建新30及原86浏览器执行项通过，78张最终新／代表图逐张复核，临时资源清理和日常进程身份已独立确认。完整UX-03／T19／T24仍未完成。

导航保留普通文档流，不要求自然向下读财报时仍常驻。仅调整股票图表的超窄屏滚动预留和640–760px顶栏留白，不缩字、不降低44px导航触控或302px画布，不更改App滚动owner、原五秒、entry、焦点和用户取消规则。无后端、迁移、依赖、来源或金融许可变化，不切换日常0033。

## 回归依据

原核心浏览器测试在`chart.scrollIntoView({block:'start',behavior:'instant'})`后只等`aria-current=location`再截details图；geometry检查横向范围，没有验证导航top与header边界。上一轮最终305图可见第一行被104px顶栏遮住；需要新增实际矩形和命中断言，不能以原core绿色结案。

初始候选为≤389px局部232px scroll-margin；值与断点待真实测量。以旧最终构建`index-BxHd0pdG.js`／`ae6051f2aba3a8a5b4bb84cd2856617a328dc0e806ec24d79975f0c37bf770f1`、`index-DxrKeDYP.css`／`1cc497c8507b93708df9d3ec11df69ea27a32e4b72ddb6aa3f9428c0da4e0853`先跑反例，保存原退出、图、矩形和资产摘要，不自动重试。

## 验收要求

- 程序定位、真实键盘Enter、显式冷`#stock-daily`和Activity往返／resize分别验证；不通过强写history或locator制造就绪。
- 305工程视口与320独立项目区分；实测375、389／390、639／640、760／761换行边界，另保1024及1280／1440宽屏。
- 所有链接实际矩形在header下且视口内，触控至少44px，多个点的`elementFromPoint`命中该链接；不只检查高亮或父容器。
- 原完整金额、日期、真实非空302px画布和宽屏五核心首屏保持。滚动／切区间／resize不新增资料GET；冷文档正常首读、Activity合法重核单独计数。
- 封闭合成DTO、Service Worker／WebSocket阻断、未知请求拒绝；成功响应与资产取实收body摘要，runner终态与proof分别核对。
- 实际查看最终图，检查新owned预览退出／后代清理，并只读核对日常进程身份；不发SQL或改日常数据来满足测试。

## 红测与首候选

[样式合同红测](../artifacts/stock-navigation-css-red-20261022.xml)1失败／1通过，仅证明缺少局部规则，非浏览器几何证据。[原构建305反例](../artifacts/stock-navigation-visibility-before-20261022T104436Z-74f6dbdc9ad44c18a207a764ed532050/run-receipt.json)原命令exit1、Node48880 exit1、Job后代0：导航高100px，首行top68.09375小于header.bottom104，前三链接三处命中全false；画布235×302、横向宽度305正常。原PNG、11个成功HTTP实际body摘要和原trace分别保留。proof的finally时点runner状态不替代真正退出，最终proof明确incomplete。

仅新增≤389px直属股票图表232px规则后，[局部43项](../artifacts/stock-navigation-css-green-20261022.xml)通过；首构建34945 exit0（2532模块、10dist）。[第一次新24](../artifacts/stock-navigation-visibility-final-20261022T104635Z-0d67c74b50c94ede8687fd0ad4abc01d/run-receipt.json)原16223／Node40608 exit1，17通过／7失败，不能称交付：

- 六个Activity流程在最终GET计数失败；事实各1、两个refresh各2。原hook的`staleTime:0`使恢复时正常重核，非CSS引入的采集或事实读取。只修新测试的模型：隐藏时精确不增，恢复状态各恰加1，随后resize／定位不再增；保全部DOM、几何、范围及焦点断言，不改生产请求策略或期限。
- 工程305的宽度扫描在640发现scrollWidth660，clientWidth640。导航本身已在顶栏下、画布仍302；原header单行最小内容在639／640布局切换处溢出，正在定位修复，不删除640断言或隐藏横向溢出。

首候选全量[6192通过／12跳过](../artifacts/stock-navigation-frontend-final-20261022.xml)原70760 exit0，175文件；它早于后续header修正，保留原范围，不预标最终。ESLint14847 exit0。新测试启动前已将会替换performance的Playwright Clock改为Date-only Proxy，原生navigation断言保留；该准备问题未混入真实305反例。

640–760px修复仅收紧header横向padding为20px、主导航左margin为0，字号、72px高度和完整标签不变。比只改margin为8px多留空间给五字错误标签及注意符；[新增样式红测](../artifacts/stock-navigation-header-css-red-20261022.xml)原两条通过、新一条失败，[局部44项](../artifacts/stock-navigation-header-css-green-20261022.xml)随后通过。没有设置横向overflow隐藏。

加入全部顶栏按钮／文字范围／命中和第5个故障态流程后，[第二候选新30](../artifacts/stock-navigation-visibility-final-20261022T105647Z-154b46ba4b57413d84b760fd6e45bdca/run-receipt.json)原20498／Node46512 exit1、Job后代0：原四流程24通过，新6流程均在`goto(networkidle)`超时35秒，尚未进入几何断言，不能称全轮通过。desktop实际11次API各一次、9个200取实际body摘要，两个503只实收头；trace的scans503 receive仍为-1。它证明等待网络空闲未返回，不证明业务循环或远端故障。仅将新第五流程换为`domcontentloaded`，继续等待真实画布／导航及未核标签就绪，不增加期限、不删640或几何断言。

## 最终构建与新浏览器结果

最终生产仅两处CSS：`stock-profile.css` SHA-256 `42f54643efe61d74b6b3ca67a6802d1296eec6135ebdc1f2fee368b3e21b8603`；`styles.css` SHA-256 `681b7e7a92ea3d577779ed73f523d51388ce57307a3b59ec95a55a7b2ed813ca`。App、导航组件、读取hook及数据库不改。构建37065原exit0：2532模块／10dist，主JS `index-BGljULAZ.js`／`11e4cad672c835a5b45e9d97f0017fc608ee84128e48ab3c0f7a49c1aad764f2`，CSS `index-DCPLr29K.css`／`19df24774aa2d036b5ee2809323e45072a27f97f244edf3d8b41fd81ffd31b2e`；大包提示仍在，不计性能达标。最终ESLint53532、相关Prettier均原exit0。

[最终全量单测](../artifacts/stock-navigation-frontend-final2-20261022.xml)原85696 exit0：6193通过／12条件跳过，175文件／6205节点，零失败错误；XML SHA-256 `d6841bf656f81e46242f61999eaa43650e31e165699a4e444318a7d5467ae82f`。控制台168.01秒与XML174.3544448秒分别记录。独立比对旧6202节点多重集全部保留，净增恰3条样式合同测试，12项skip集合不变。

[最终新30](../artifacts/stock-navigation-visibility-final-20261022T110206Z-50f847fdacd2445dbdbecc9db3e46387/run-receipt.json)原74972及Node44728 exit0，29秒，五流程×六项目1440／1280／1024／390／320／工程305，零跳过／重试／flaky／错误。30proof与真正runner封存一致，60原PNG字节及尺寸摘要匹配；366计划对应366实收，354个200取实收body摘要并匹配计划，12个503仅头／状态，不冒充错误体摘要；210实收资产下载匹配10dist。10生产源／2浏览器源与10dist前后保持，Job后代0。独立复核73组实际几何，保原44px导航、302px画布及完整金额。

| 实际clientWidth | 顶栏高 | 导航top | 导航高 | 页面scrollWidth |
| ---: | ---: | ---: | ---: | ---: |
| 305 | 104 | 118.094 | 100 | 305 |
| 375 | 104 | 117.922 | 100 | 375 |
| 389 | 104 | 169.922 | 48 | 389 |
| 390 | 104 | 117.922 | 48 | 390 |
| 639 | 104 | 117.547 | 48 | 639 |
| 640 | 72 | 96.234 | 48 | 640 |
| 760 | 72 | 96.047 | 48 | 760 |
| 761 | 72 | 91.938 | 48 | 761 |

640错误态也实际测量：完整未核标签及注意符存在，六个顶栏按钮三处命中均真；最右设置按钮593.5–633.5，距640右边界6.5px。结论限当前字体与完整已测标签，不宣称任意长度均容得下。320项目实测clientWidth320；305是独立工程伴随，不重标成实际320经典滚动条设备。

## 原交互回归

原外层30164 exit0，三套JSON／JUnit实际10＋20＋56＝86，零失败、跳过、重试或flaky；不能仅从退出0推数量。三套各有真实poll exit0、cleanup wait0、Job后代0，均未请求强制终止。10生产文件、6个原spec／config和10dist跨套保持且独立逐文件重算一致。

| 回归 | 实际数 | 原始回执 |
| --- | ---: | --- |
| 股票核心五宽 | 10 | [receipt](../artifacts/stock-navigation-reg-core-20261022T110307Z-4f63f515d67b4f5db47057b0f0fa919c/run-receipt.json) |
| 股票查询 | 20 | [receipt](../artifacts/stock-navigation-reg-stock-query-20261022T110325Z-7527d04628284177ad963ff27ef9f573/run-receipt.json) |
| 市场交互四宽 | 56 | [receipt](../artifacts/stock-navigation-reg-market-20261022T110453Z-f9d9df83f1574af687eb695a04e5bd65/run-receipt.json) |

本轮正式浏览器合计116执行项，旧失败及候选不相加。主张仅为当前构建的封闭合成DTO交互，不继承旧版本来源／API／Worker验收。

## 最终截图与资源

最终新60张原PNG全部实际查看：root桌面／1280各10，A平板／390各10，C320／工程305各10。root另看原core10，A另看原market的stock／ETF returned四宽各4，共78张实际目视。原回归生成162张原图（core10、query40、market112），市场另有96附件副本；新旧222张原图中仅上述78张目视，不称全图目视。原市场代表路径为`market-activity-{stock-hidd-38340,etf-hidden-e0f77}--live-DOM-range-and-details-{desktop,tablet,mobile,engineering-305}/returned.png`，位于上表market的browser目录。

未见新增导航文字遮挡、横溢或可见金额／日期裁切。305的双行导航第一行完整，640错误态的长标签、注意符和设置均完整。多数窄屏OHLC、量额和展开依据仍在画面下方，靠几何／原断言而非截图文件名支持；工程305错误态的后图实际resize到640，不能标305。原ETF returned属于普通阅读位置，导航上沿贴近顶栏，不作为ETF冷定位全部无遮挡的证明。

独立资源检查在11:10:48.6508388Z～11:11:15.0106195Z确认七个已知测试Node PID均退出、4174无监听；root又在11:12:26.5167226Z核对[原始基线](../artifacts/stock-navigation-resource-baseline-20261022.json)与[最终记录](../artifacts/stock-navigation-resource-final-20261022.json)：六日常进程的native UTC七位启动时间及exe逐字段相同，127.0.0.1的8000→24964、5173→33476、15432→35352保持。第一次PowerShell自动将ISO转DateTime导致字符串比较误报，改用原始JSON字符串精确比较后无差异；不是实际进程变化。未发HTTP／SQL或停止日常服务，不声明自然运行业务库全指纹静止。

## 后续边界

README／TODO按本有限单元同步。UX-03余项改为七类具体被动展开状态，不以未发现更多问题代替验收；ETF长公告宽屏版式仍单独优化。来源许可、完整模拟、自然到期／多日和T19／T24不由CSS测试授予完成结论。
