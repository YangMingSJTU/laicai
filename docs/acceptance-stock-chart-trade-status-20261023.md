# 股票日线历史停牌图示验收

## 交付范围

按[两方案比较](stock-chart-trade-status-plan-20261022.md)复用已准入股票行的trade_status，不新增日历DTO或来源。独立可选`suspendedDates`不进入共享Bar或窗口身份；未提供状态不宣称零停牌，提供空数组才表示本段零条。日期去重后与当前可视bars相交，菱形、价格专属提示、计数及原生details清单使用同一日期段；不补自然日、不删停牌点、不改close／MA／轴数值或主报价。

复用原图下说明行，常显“本段来源标记停牌 N 条”，详细日期同页展开。保302／255px画布、44px控件及原字体。Activity、等内容GET和元数据更新保局部窗口；父快照／范围变化仍复位，真重挂回完整本区间，不新增持久化或读取权限。失败、空数据及撤权移除旧标记。

## 失败与修复

现有“中间停牌、最新交易”夹具取得真实首红：6项中5失败／1通过；补齐后24新项及旧回归253通过。边界候选4失败是新测试比较formatter函数身份和未等待Query DOM，不算产品根因；只修新测试，未改旧断言／期限。

首轮[实际四宽](../artifacts/market-all-range-trade-status-final-20261022T160048Z-e84a0d00abe94bb0ae3e687ea2ced62a/run-receipt.json)4失败，direct48800原poll／wait1、Job0，无终止请求。真实图证明ECharts默认showAllSymbol=auto按轴标签先忽略密集点，逐点diamond也会消失；305默认67条、其它宽重挂207条复现。手机提示还左溢裁掉价格。修前6424通过的完整前端仅保候选，不能据此称视觉正确。

仅提供状态时，收盘价series显式showAllSymbol=true，普通点仍symbol:none，MA与未提供状态的入口不变。提示同条件confine在图容器内，max-width:100%、border-box、white-space:normal，保完整文字而非隐藏／省略。新增两节点先后取得符号及提示约束红测（各26中24通过／2失败），最终7文件255通过；像素>5、实际文字几何和原期限均未放宽。

## 单元与构建

最终完整前端原10509自然终态exit0：[XML](../artifacts/stock-chart-trade-status-frontend-final2-20261022.xml)6426通过／12条件跳过、182文件／6438节点，零失败／错误；SHA `e78ddcd942fbdbe8ec238b492274395d43b724b0bcf07bfed0b0adaae12b2b1a`。控制台260.63秒与XML根287.2504446秒分开记。独立确认原6400节点全保、恰增26，修前6424→最终恰增2，三份12项skip集合相同。255专项含于全量，不相加。TSC、ESLint和四修改／新增文件格式检查通过。

新26项覆盖中间／末点／单点／全停牌／空／未提供、日期去重与陌生日期、局部边界、原值／预热MA／轴、同内容及元数据更新、Activity、真实父身份、绘图失败重试和403／503／非法DTO撤下。新测试宿主不替代真实图表库行为。

最终构建原10413 exit0、2533模块／10dist，原大包警告保留，不计性能达标。固定资产为index-VuUUQw0k.js／`4864409be96273e82d0e6a44c68acc1265b147a64a2052fed1d8470dde14e709`，index-DOp856DH.css／`6305dbfe6f89d8c3fc3059d920b4114ec5196d45dc5211139145ce223bfe8893`，PriceChart-DIoE9rbw.js／`c3a43f1926170f6b0b8824572123a3588f893a479933ca263e10f489f26c16f7`。

## 实际浏览器与视觉

新[四宽原回执](../artifacts/market-all-range-trade-status-final-20261022T160807Z-cae751a0927e46b3843fac2bef01b118/run-receipt.json)原84254终态exit0，4通过、13.708175秒；direct36052原poll／wait0、Job0，无终止请求。股票207条2026显式合成记录，最新交易、中间三停牌；生产getter准入不冒充真实采集。四宽为1440、1024、390和工程305，后者不是实际320设备。

默认3m与重挂all的标记邻域金色像素分别32／31、32／32、32／33、32／32；实际悬停的1307.00四宽均为完整单行，全提示框、所有文字行位于可视图内，无内部溢出。手机长说明自然换行，触屏可用原生日期清单，不依赖hover。局部缩放／键盘平移和复位按同一日期切片，wheel真实滚页面160px而窗口不变，局部额外GET0；同内容按钮GET重读（闭合DTO，非监听API）、Activity同DOM及125条窗口、换品种真重挂207条、403撤下均通过。没有新case的native reload证据。

4proof闭合128实收响应＝108个200正文实际哈希＋20非成功仅头／状态，28次实际资产下载匹配固定dist；未保存原DTO正文，不称原字节跨栈重放或正常API联验。新8张原PNG摘要、大小及IHDR逐项匹配并逐张查看，未见新增裁切或横溢。

原93372整体自然终态exit0，旧spec／config／断言／期限未改；与新4同一构建执行以下回归：

| 原回归 | 项数 | 直接PID | 原回执 |
| --- | ---: | ---: | --- |
| 全部区间四宽 | 8 | 32752 | [receipt](../artifacts/market-all-range-status-all-final-20261022T160927Z-94a81501590542e5b084d676df613cc0/run-receipt.json) |
| 局部窗口四宽 | 8 | 39196 | [receipt](../artifacts/market-all-range-status-window-final-20261022T160954Z-5be87d5af0fb48c88fb7db0bee0ec8d9/run-receipt.json) |
| 股票核心五宽 | 10 | 39672 | [receipt](../artifacts/market-all-range-status-core-final-20261022T161017Z-3ab4cd4040db429d919b5c61fb17e2ad/run-receipt.json) |
| ETF资料与长公告 | 16 | 43912 | [receipt](../artifacts/market-all-range-status-fund-final-20261022T161042Z-803b263300fb41adb0566a811219e2da/run-receipt.json) |
| 市场导航与阅读恢复 | 56 | 9036 | [receipt](../artifacts/market-all-range-status-market-final-20261022T161116Z-b4729e7e2e7a48d48b944eacaa2d299a/run-receipt.json) |

新4＋旧98共102项逐节点通过、零skip／retry／flaky／错误，六个直接runner均poll／wait0、Job0、无终止请求。六组871源／10dist前后及封存版本相同，1048资产实际下载摘要／大小吻合。97proof、198原PNG中188有原协议SHA绑定，旧core10图没有该字段，不补造；未逐张目视旧190图。

root另看核心桌面首屏、ETF手机局部窗、ETF手机默认摘要、股票手机返回各一原图，与新8共12张唯一新／代表图。定位后的镜头可能有父按钮、画布顶部、主报价或成交额在屏外，不把屏外金额DOM几何当截图同屏证明。核心桌面完整canvas与五个核心区域仍由原实测锁住。

## 资源与边界

16:19:57.3493276Z–16:19:59.4437038Z[独立原生核验](../artifacts/stock-chart-trade-status-resource-final-20261022.json)确认六成功runner及首败48800均不在，4174／8046无监听；六日常PID／七位UTC启动时点／路径与5173／8000／15432 owner逐字段匹配原基线。SHA `dee64d1be187d8544022391bde93323dbfd3d6fc2030577c123073798b815615`。原Job后代清理和退出仍由对应receipt证明，不用PID缺失倒推正常退出。

本单元只改三个前端生产文件及新增一份26节点单测、两份浏览器文件，无后端／迁移／依赖／来源或金融许可变化，不重新执行前轮PG或把16912后端结果重标为新运行。不切日常0033；进程匹配不代表自然运行的业务库全指纹不变。不证明完整缺数据日历、价格归一化、性能、多日或整体MKT-04／T19。
