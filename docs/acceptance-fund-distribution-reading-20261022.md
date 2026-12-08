# ETF分配历史阅读连续性验收

## 范围与状态

按[技术方案5.41](technical-plan.md#541-etf分配历史的阅读连续性)完成ETF官方分配历史的局部阅读链，不增加整块折叠或二级页面。本有限单元已通过：最终前端6190通过／12条件跳过，同一最终构建的新32及原221浏览器执行项通过。失败与候选结果按原范围留档，不重标为最终通过；完整UX-03、T19、T24仍未完成。

真正挂载和手动重读只核新首二十，同Activity保原可信前缀；公告和检索范围沿用独立被动开态。getter及聚合核验保原快照、时点、数量、身份、排序和完整游标边界，不保存事实或读取许可。追加重试／终页同控件焦点、撤权后失败不复活、晚取消隔离、整区缩水与冷来源优先分别验证。

## 已有红测与局部结果

- [入口生命周期红测](../artifacts/fund-reading-lifetime-red-20261022.xml)：三项均在initial overview pending时发现提前分配GET。只等待总览结束再创建reader；明确无行情／失败仍独立读取，不把报价成功当资料许可。
- [几何红测](../artifacts/fund-reading-geometry-red-20261022.xml)：37项中8失败／29通过，缺少分配追加闭集、合法pending等待及整区缩水入口；实现后37项通过。
- [root组合](../artifacts/fund-reading-root-green-20261022.xml)：99项通过，包含新入口3、新几何37及原策略入口3、App56；App在原50上增6项，未更改既有断言或五秒期限。不与未来全量结果相加。
- [getter既有边界红测](../artifacts/etf-distributions-api-reading-getter-red-20261022.xml)：22项中第三页正常正例通过、21项失败；覆盖坏请求先GET／TypeError、取消边界。新增纯聚合export不存在另作为新能力准备，不冒称现有漏洞。
- [getter最终局部](../artifacts/etf-distributions-api-reading-final2-20261022.xml)：新增70与原71共141项通过；中间跨realm的AbortError识别失败保留，不与最终结果相加。
- [布局等待红测](../artifacts/fund-distribution-reading-pending-layout-red-20261022.xml)：23项中3失败，真实组件DOM调用整区约束时，初读、保留23条重读、追加均过早允许缩水定位。修复仅增加section后代pending标记；根级startup原本能看到section标记，不称所有路径均有漏洞。
- [尾行焦点红测](../artifacts/fund-distribution-reading-tail-focus-red-20261022.xml)：27项中2失败，23条刷新为首20时，仍在被删除行的toggle／link焦点落body。复用行级卸载保护后，[局部187项](../artifacts/fund-distribution-reading-tail-focus-green-20261022.xml)通过；外部及保留行焦点不抢，父wrapper撤回保护仍在。

## 保留的全量失败

[第一次全量XML](../artifacts/fund-distribution-reading-frontend-final-20261022.xml)文件名虽含final，但原进程明确exit1，不能作为交付：实际6153通过、1失败、12条件跳过，另StockDailyChart导入失败（XML另记一个失败节点）。根从仓库目录直接传`--root frontend`启动，既有CSS测试依赖frontend工作目录，因而ENOENT；修正启动目录，不改该测试。Catalog原测试在基金资料失败后立即断言另一区块完成，实际分配仍在读取；将独立等待分配自己的同名标题，保留可见断言和原超时。同时单独修复基金资料初始总览pending时临时挂载的真实生命周期问题，不能用改等待冒称生产问题已解决。

[基金资料入口红测](../artifacts/fund-profile-catalog-lifetime-red-20261022.xml)三种总览结果均在仍pending时发现一次提前profile GET；门控后初始零请求、结束后profile及profile-refresh各一次，分配仍各一次，同页只保留一个资料／分配区。原有三项入口测试增强这些断言，未新增三项后再重复计数。[正确目录的第二次全量](../artifacts/fund-distribution-reading-frontend-final2-20261022.xml)原进程仍exit1：6181通过、1失败、12跳过；仅旧FundProfile测试前置等待金额遇到报价摘要与资料区两个合法同值。只把前置等待定位到资料区，保留后续整页撤回及缓存清除断言，原失败与[相关组合失败](../artifacts/fund-profile-catalog-related-final-20261022.xml)均留档。

## 旧构建浏览器反例

[原始运行](../artifacts/fund-distribution-reading-before-20261022T084056Z-4f6f94546a624d3b91c5cec111e2962f/run-receipt.json)在原3934 JS／1cc4 CSS单次桌面首流程真实失败：A读43条→B首20→返回A应核新首20，实际始终43且没有新首批GET。非缺少新marker、空夹具或路由准备失败。原句柄4540、Node17820明确exit1，Job关闭前活动后代0，14个生产文件、2个浏览器源及10项dist前后完全一致；4174随后无监听，不自动重跑。

## 候选构建留档

第一候选构建句柄9912实际exit0：2532模块、10项dist；主JS `index-DEU73KYX.js` SHA-256 `59c8e18dfe4c2d945fcd69e8dce85cdd7e618f2b35b5af4b8c2918bf243cbb82`，CSS仍为`index-DxrKeDYP.css`／`1cc497c8507b93708df9d3ec11df69ea27a32e4b72ddb6aa3f9428c0da4e0853`。保留大于500kB的构建提示，不宣称首屏或P95达标。

[第一候选浏览器](../artifacts/fund-distribution-reading-final-20261022T084621Z-e6613284c524459291bf66b3a8a234df/run-receipt.json)原句柄43829／Node41368明确exit1：30通过、2失败，不能称整轮通过或把跳过计入。桌面／平板在第一次深读时错误保存为左侧`real-profile`，尚未执行刷新；手机／305单列的深读流程通过。共有62张原PNG（60张场景图及2张失败图），不是64张。548次计划对应540次实际响应与8次取消；496个成功200响应均实际取body哈希，44个非成功仅状态及头，280次资产下载匹配。32proof为30passed、2incomplete；Job后代0、源／构建哈希不变、4174释放。

根因不是两列强制等高：现有grid已`align-items:start`，而是capture只比较顶部、同top不覆盖，也未在同top时区分旧列是否已经结束。[新增8项纯DOM回归](../artifacts/fund-reading-grid-capture-red-20261022.xml)真实3失败／42通过，原实际选profile；仅在严格同top、旧列bottom≤阅读线且新列bottom>阅读线时优先仍跨线的列。两列都含线／都已结束保原选择，隐藏列不参与，detail-start及非tie逻辑不变；不改CSS、App owner或写存储。[六文件347项](../artifacts/fund-reading-grid-capture-green-20261022.xml)随后通过。需重新构建和完整验收，不重标第一候选。

第二候选构建原句柄23632明确exit0：2532模块／10项dist；主JS `index-ud5Gok-2.js`／`d1a10c4a7ccf8b5c2b71bab500aa9f05f4ffed8ee555030f32f5c154e3dab75c`，CSS仍为上述1cc4。

[全量final3](../artifacts/fund-distribution-reading-frontend-final3-20261022.xml)原句柄84183明确exit0，167.28秒：162个文件通过、12个文件条件跳过，6190通过／12跳过；XML SHA-256 `d0b0ced16939f8c6e43bc11c99e56189f39e3c93922fccf3e2f613c3a3c57cdc`。旧6051个case多重集全部保留，净增151，12项skip集合相同；局部结果不与全量相加。原Catalog仅改独立异步等待、原FundProfile仅改作用域等待，不能说全部旧测试逐字未改；原分配组件19项仍逐字未改。最终整站ESLint、相关Prettier及构建通过。

[第二候选新32流程](../artifacts/fund-distribution-reading-final-20261022T085727Z-4bb50680b4ee48afa2e2ce665e75d8b2/run-receipt.json)原句柄45790／Node22788明确exit0：32通过、零失败／跳过／flaky，32proof均passed。64原PNG及其64个摘要匹配，588次计划对应580次实际响应＋8次取消；536个成功200实际取body哈希、40个503与4个403仅状态及头，308次资产下载匹配。14个生产源、2个浏览器源及10项dist保持，Job活动后代0，4174随后释放。截图目视与旧交互回归另核，不能只凭新32判整轮通过。

## 回归失败、独立观测与布局修正

[旧策略32项回归](../artifacts/fund-distribution-reg-strategy-20261022T085941Z-3bd1674ce84e4b3aa1b4c6c68e1ec8f3/run-receipt.json)原外层句柄82604明确exit1：31通过、1桌面深读刷新失败，实际Y895与中性H2期望1899差1004px。同case另三宽通过，不直接归为偶发或改原2px／五秒边界。首个suite失败后序列停止，当时后续7组未运行；Job活动后代0、构建及源保持。原日志、失败PNG与trace均保留；原失败的精确原生事件／owner取消原因没有直接证实，后续绿色不抹去此限制。

[一次独立观测](../artifacts/fund-distribution-strategy-diagnostic-20261022T094020Z-87e866a1aaf34049a92e41bae55c689c/run-receipt.json)原句柄78203／Node18984 exit0：原桌面deep用例21.218秒通过，未复现895；没有据此关闭原失败。独立spec导入原spec并加观测hook，原spec SHA `2d20fdb4c177e907485621c561dfd641a81d7ce138e3baf28443f1ac043c088b`不变，原35秒／6秒／410秒及外层420秒不变，默认列表不重复注册。102条／5个文档记录未达512上限；fixed新文档承接4282／offset2403.078125后，App在359.1ms正确滚到1899。无pagehide／popstate记录不能证明事件未发生；观测会读取布局、可能改变时序，未直接读取App私有取消原因。源／构建均保持、Job后代0及4174释放；此运行不与正式浏览器通过数相加。

另确认一个独立可达的初始布局缺口：总览pending而fetchStatus暂停时，该身份fetching计数为0；已绘制的临时unpublished根与观察占位却没有pending标记。[真实组件DOM＋显式单位几何红控](../artifacts/fund-reading-overview-layout-red-20261022.xml)三种结果均实际得到895而不是应有的null；这不是原浏览器事件已复现的证明。仅给初始quote section加`query.isPending`后代marker，[七文件124项](../artifacts/fund-reading-overview-layout-green-20261022.xml)通过；已结束但无行情／失败仍移除marker，独立GET数和原owner期限不变。重建的第一次TSC发现新增测试`QueryCache.find`缺少类型要求的queryKey，构建原exit2、未产出新dist；随后只补测试查询过滤器，不改业务行为或原断言。

随后只将该测试查询改为精确`['service','v1',id,'overview']`，不改断言／期限。原句柄28703的全量final4也实际6190通过／12跳过，但测试过滤器修正后的最终全量另跑，不重标此份。构建原句柄35330明确exit0：2532模块／10项dist，主JS `index-BxHd0pdG.js`／`ae6051f2aba3a8a5b4bb84cd2856617a328dc0e806ec24d79975f0c37bf770f1`、CSS仍1cc4；以这版重新运行新32和旧221，先前图与通过数保留原候选范围。

## 已完成的候选截图检查

第二候选的64张原PNG已分工逐张实际目视：root桌面16、A平板16、C手机16、B工程305共16。金额`999.12345678`及日期完整，撤回红块、重试／停续／末页控件和焦点圈可读，未见本单元新增横溢或遮盖数据。部分截帧仅在列表中段，不能凭文件名证明画面外的恢复依据或36小时提示；后者依原断言／proof分别核验。工程305不是实际320设备验收，正常滚动上缘内容可进入固定header后，不宣称全历史同屏。

宽屏左侧短基金资料结束后的大片留白为既有双列版式，已作为独立视觉债写入TODO，不将功能无溢出说成版式已完善。上述为第二候选检查，非下方最终构建的截图证据。

## 最终构建与自动验收

最终构建原句柄35330 exit0，仍为2532模块／10项dist：`index-BxHd0pdG.js` SHA-256 `ae6051f2aba3a8a5b4bb84cd2856617a328dc0e806ec24d79975f0c37bf770f1`；`index-DxrKeDYP.css` SHA-256 `1cc497c8507b93708df9d3ec11df69ea27a32e4b72ddb6aa3f9428c0da4e0853`。整站ESLint、相关Prettier、TypeScript构建与`git diff --check`通过；大于500kB提示保留，不宣称性能目标达标。

[最终全量final5](../artifacts/fund-distribution-reading-frontend-final5-20261022.xml)原句柄20109 exit0：6190通过、12条件跳过，162通过文件／12跳过文件；XML 6202节点、零失败／错误，SHA-256 `f3de28a3731da15bf4443e4965295565fc294b8090e0355d0d19709c0470cc62`。控制台171.03秒与XML175.5245843秒是不同计时口径。独立多重集比对保留原6051节点，净增151，12项跳过集合不变；不将局部运行相加。原Catalog与FundProfile仅调整独立异步等待范围，原分配组件19项逐字保留。

[最终新32](../artifacts/fund-distribution-reading-final-20261022T100501Z-5bbf81928a154770a6942f996023ba7a/run-receipt.json)原句柄74013及Node48232 exit0，四项目1440／1024／390／工程305，各8流程；零失败／跳过／flaky，32proof均passed且与最终runner结果一致。43条合成公告按20／20／3核验：重挂／手动首20、同Activity前缀、503同cursor、403后503不复活、晚取消隔离、坏页停续、深处缩水／冷来源优先、用户滚走后不迟跳。普通首批刷新503保原前缀但标未核且不能再沿旧cursor追加，成功新首20才原子替换。

588次计划对应580次实收响应与8次取消：536个200实际body摘要、40个503及4个403仅头／状态（客户端抛错前未读错误体）；308次实收资产下载匹配。64原PNG摘要全部匹配，14生产源／2浏览器源／10dist前后保持，Job关闭时活动后代0。仅封闭合成DTO，不冒称真实来源、API或数据库验收。

最终原回归序列句柄12332 exit0；各suite实收JSON／JUnit及原direct exit均为0，零失败／跳过／flaky，源与资产均保持，Job关闭时活动后代0：

| 回归 | 执行数 | 原始记录 |
| --- | ---: | --- |
| 策略阅读 | 32 | [receipt](../artifacts/fund-distribution-reg-strategy-20261022T100655Z-750f79ba87994a1192fe6cc83ccae637/run-receipt.json) |
| 原策略 | 7 | [receipt](../artifacts/fund-distribution-reg-strategy-legacy-20261022T100816Z-3f155726595348989115b8cede20558f/run-receipt.json) |
| 实验阅读 | 28 | [receipt](../artifacts/fund-distribution-reg-experiment-20261022T100825Z-9e4fa0af794f4b3388e0d2c549cbe876/run-receipt.json) |
| 原实验12定义×4项目 | 48 | [receipt](../artifacts/fund-distribution-reg-experiment-legacy-20261022T100930Z-e10729cf7e7e405e8ce1781edae667be/run-receipt.json) |
| 股票查询 | 20 | [receipt](../artifacts/fund-distribution-reg-stock-query-20261022T101000Z-43e99156114743bebb16159777dafea9/run-receipt.json) |
| 运行信息 | 20 | [receipt](../artifacts/fund-distribution-reg-collection-20261022T101127Z-62148809cabb47ada69e2dbfd1cacd93/run-receipt.json) |
| 股票核心五宽 | 10 | [receipt](../artifacts/fund-distribution-reg-core-20261022T101316Z-0e2063d5908d4fbfa534a38c8431486c/run-receipt.json) |
| 原市场 | 56 | [receipt](../artifacts/fund-distribution-reg-market-20261022T101334Z-48697269bd6545b3a12368ab20fa8e3a/run-receipt.json) |

合计221原执行项＋32新执行项＝253，不含单独诊断的1次桌面观测。原策略spec和期限不改，最终四宽深读刷新均通过；独立pending布局红绿修复与历史事件精确成因仍区分记录。

## 最终截图与资源复核

最终新64张原PNG再次逐张实际查看（不是复用第二候选目视）：root桌面16、A平板16、C手机16、B工程305共16；另查看原策略9、股票核心10、实验8代表图、市场8代表图，共99张。原221生成367张原图，市场另有96附件副本；本轮431张原图中实际目视99张，不宣称全图目视。代表路径和独立复核见[审查记录](../artifacts/fund-distribution-reading-independent-review-20261022.md)。

未见本单元新增金额／日期裁切、横溢或焦点圈遮挡。严格区分截帧：503重试图是恢复到40条后的状态，坏页图顶部alert可能离屏；被动依据及36小时提示有部分在帧外，依原断言与proof支持而非文件名。wheel图刻意保留离屏焦点，另一图是程序返回，不冒称用户重新聚焦。原市场returned图非默认首屏；实验图不证明屏外完整点表或折叠来源全文。305股票图仍可见双行导航首行被顶栏遮住，为下一有限单元，不因原core自动通过而勾完。

2026-10-22T10:25:15.3317805Z～10:26:39.9695693Z独立只读复核：4174无监听；最终八组日志的37个不同Node PID均已消失，未发现Chromium测试进程；新32的原Node48232及Job清理已由独立检查确认。8000／5173／15432仍归原24964／33476／35352；六个日常进程的native UTC启动时刻及exe逐项一致。八份旧receipt未保存direct Node PID，不补造该字段；Job活动后代0与随后日志PID消失分别记证。不发HTTP／SQL，不将进程身份保持泛化为日常业务全指纹固定。

## 交付边界

普通测试和封闭公共DTO浏览器不访问来源、日常API／Worker或数据库；未升级、重载或接管日常0033，无后端、迁移、依赖或许可变更。本单元通过后继续305导航及宽屏长公告版式，完整UX-03／T19／T24仍单列。官方公告只是有限显示资料，不证明完整公司行动覆盖、TTM、账户资格、扣税或实际到账；不开放真实模拟许可。
