# 日线图局部缩放与复位验收

## 范围与实现

按[有限方案](price-chart-window-plan-20261022.md)增加图下原生放大、缩小、复位及平移控件。日期段、可视／总条数常显，说明仅改变图中日期；主报价、OHLC、原事实截止及来源不随局部窗口改变。不增加二级页面、内部滚动、依赖、后端或迁移。

本单元有限结案：最终6382前端通过／12条件跳过，同构建新8＋原82浏览器执行项通过，19张唯一新／代表图已看；源码、dist、原终态与临时资源分别独立核验。全产品计划仍继续，不以本次代替完整MKT-04／T19。

新增纯索引算法，生产共六文件：算法、PriceChart、局部CSS及三个调用入口。控件更新原图实例，不逐步销毁；MA先使用完整原数组或预热计算，再与价格同时裁切。轴范围包含已开启的有限非null均线，关闭的均线不参与范围。原302px股票／较宽ETF与255px手机ETF画布保持，十字光标明确开启；未接管wheel或注册dataZoom。

局部索引只在React内存：品种／模式／采用快照／父区间／价格日期内容变化复位，真卸载不缓存曲线；同内容新数组、同快照新收据、检查钟及MA开关不复位。Activity清理绘图effects但保留窗口与DOM。失败仍局部提示，明确重绘不发行情GET。

## 红绿与全量

首候选把窗口参数命名为`window`，遮蔽浏览器`window.matchMedia`，72项中8失败；重命名参数修复，不放宽断言。随后加强轴范围反例：同一103项中101通过／2失败，证明最后两价格200／201对应的原MA120／140.2及110.05被价格轴裁掉；服务端原MA同样失败。修复轴范围后同103全部通过，原MA数值不改，关闭MA反例仍保持原价格轴。见[真红](../artifacts/price-chart-window-ma-extent-red-20261022.xml)与[绿测](../artifacts/price-chart-window-ma-extent-green-20261022.xml)。

加强前全量6379通过／12跳过、轴修复后但日期文案修正前6382通过／12跳过均保留为候选，不重标最终。最终[完整前端XML](../artifacts/price-chart-window-frontend-final3-20261022.xml)原58698 exit0：6382通过、12条件跳过，180文件／6394节点；SHA-256 `fa265f5c6b03b7e74eb603dc5ec5b84f3d7b51713a9fdcb1ba47bb122578333d`。控制台281.42秒与XML根297.4949973秒分开记录。独立核对旧6306节点多重集全部保留、12项skip集合相同，恰增88＝54算法＋31窗口组件＋3调用身份测试。定向103、调用108与全量重叠，不相加。

最终构建原75607 exit0，2533模块／10dist；主JS`index-_HPILjjg.js`／`ae6d77f1e43980db8b5fc22798f446baa5185f2835f09df23bb6ff8f0d7aa3f3`，CSS`index-CHMBZml1.css`／`8c1eaf6080eb1528510bbf3c8bba0d2a43729f6ff8013795f760c26c38151c57`，图表`PriceChart-CWz7URZm.js`／`64377660de390ee39a86835d8ff40d846d28609cf17d0569ba4c49b6190ba9f7`。大包警告保留，不计性能达标。最终ESLint／Prettier原88774 exit0；构建含生产TypeScript，新spec／config另做strict TypeScript及定向lint／格式检查。手工strict命令先后遗漏frontend工作目录／DOM.Iterable库，按项目依赖与浏览器库纠正后独立exit0，未改源或放宽strict。临时launcher Ruff／格式通过。

## 实际构建交互

[新8项回执](../artifacts/price-chart-window-charts-final-20261022T142836Z-9346c58dab3849b8ae590ae60097a62f/run-receipt.json)原14695 exit0，直接Node37104的原poll／cleanup wait均0、Job后代0、无强制终止；JSON／JUnit均8通过、零skip／retry／flaky／错误，24.842677秒。ETF／股票各一有限流程×1440×900、1024×768、390×844及工程305×844；305不冒充实际320设备。

原生键盘End→ArrowLeft精确退一条；手机两宽有真实trusted触控拖动，不只设置hasTouch。实际宽度增加8px再恢复仍保窗口，MA关开保持原样本；canvas内普通wheel使页面移动160px、局部窗口不变。每例局部阶段新增GET为0；这不含ETF原父区间按钮、返回重核或新快照读取。Activity保持同tools DOM和窗口，事实读取ETF1→1／股票2→2；新快照及换品种再回来恢复44／44或60／60完整当前输入。

8proof对应240计划与实收响应，其中208成功正文实际收取后计算摘要、32非成功仅实收状态／头，逐项与计划闭合；未保存raw body，不声称独立原字节重放。56次实际资产下载的摘要／大小与固定dist一致，16原PNG逐一核摘要／字节长度及实际尺寸。封闭公开DTO夹具通过现有生产getter准入；仅Date固定，native timers／performance／滚动／触控不替换。这不是正常监听API、真实来源、数据库或日常服务装载验收。

## 原回归及视觉收尾

首轮原核心10项中5通过／5失败：[失败回执](../artifacts/price-chart-window-core-final-20261022T142159Z-6afb429a829f4daebf30dea525544ed6/run-receipt.json)。新日期连接用了1px的`sr-only`文本，被原span裁切检查捕获；改为真正可见的“至”，不改旧spec、阈值或期限。旧候选图表8通过与这轮失败均留档，不当最终构建证据。

最终构建原41278整体exit0，原spec／config／阈值／期限未编辑，单次零skip／retry／flaky／错误。新8＋原82共90执行项，JSON与JUnit均核原节点；原poll和cleanup wait均0，Job后代0且未强制终止。

| 原回归 | 项数 | 直接Node／耗时 | 原回执 |
| --- | ---: | --- | --- |
| 股票核心五宽 | 10 | 47280／25.208573秒 | [receipt](../artifacts/price-chart-window-core-final-20261022T142909Z-4f5b6b7128ad46c7897ccd24b8f7ed14/run-receipt.json) |
| ETF完整资料／长公告四宽 | 16 | 44920／38.164927秒 | [receipt](../artifacts/price-chart-window-fund-layout-final-20261022T142936Z-f947c440f0db4cdb9a6085b8075cc4be/run-receipt.json) |
| 市场Activity／导航／阅读恢复四宽 | 56 | 17572／277.292766秒 | [receipt](../artifacts/price-chart-window-market-final-20261022T143015Z-13c25dbfc2da47b9adf66c5cde7a7948/run-receipt.json) |

独立逐文件核对四套前后及当前864源和10dist完全一致。新图表8proof／16PNG，ETF版式16proof／36PNG，市场56proof／112PNG，核心仅5正向proof／10PNG（另外5撤权节点由runner闭合）：共174原PNG，164有原协议摘要绑定；核心无该字段，不补造。ETF版式224实际响应（220×200、4×503）与计划闭合，96下载；市场1452条GET记录（1416×200、32×503、4×403）、756下载；核心55条GET记录全200，但后二者calls不升级为实收正文证明。新图表／ETF版式／市场共908下载记录摘要与固定dist相符，核心原协议没有对应实收下载字段。元数据核验不等于逐张目视174图或正常API联验。

新16张原PNG已按桌面／平板、手机／工程305分工逐张检查，root另看核心桌面首屏、ETF手机默认摘要、市场股票手机返回各1张原代表图，共19张唯一图；候选和重复查看不计入。日期、控件及股票完整金额无新增裁切或横溢。新图以滚动后的工具区为镜头，不能据此声称主报价／完整canvas默认首屏或来源全文可见；原核心首屏断言与其桌面代表图分别保留。截图元数据不冒充目视全部原回归图。

最终原生只读核验14:36:00.4611990Z：[基线](../artifacts/price-chart-window-resource-baseline-20261022.json)与[最终记录](../artifacts/price-chart-window-resource-final-20261022.json)六日常PID／七位UTC启动时间／可执行路径逐字段一致，127.0.0.1:5173／8000／15432归属保持。含候选与失败在内六个direct测试PID均不存在，4174／8046无监听，各原Job退出时后代0。未发日常HTTP／SQL、启停服务或改数据库，不把进程身份相同解释成自然运行业务全指纹静止。

另一审查者在14:37:31.1907086～14:38:01.3764427Z独立做相同原生检查，六日常身份／三端口相同、六测试PID不存在及测试端口无监听；不以root文件代替实查。第一次比较遇PowerShell自动日期转换，明确保留字符串类型后再读原生值闭合，非资源变化。

此有限交互不等于完整MKT-04／T19：任意历史覆盖、全部停牌／缺数语义、归一化比较、分钟线、性能、多日与日常0033切换继续独立。没有开启捏合或图内滚轮缩放，不把局部视窗当新行情查询。
