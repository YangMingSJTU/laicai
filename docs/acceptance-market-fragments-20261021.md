# 市场冷链接与刷新阅读位置验收

## 交付与边界

市场页面等待异步资料后定位显式锚点；用户继续向下阅读后，刷新优先恢复同一历史条目已保存的位置，不重新拉回旧hash。继续由App统一处理，不增加二级页面、读取请求、后端、迁移或依赖；日常API／Worker及原库不切换。方案见[技术方案5.35](technical-plan.md#535-冷链接锚点与同条目刷新位置)。

| 场景 | 目标与约束 |
| --- | --- |
| 新导航的合法显式fragment | 等本品种实际目标及已有读取，按当前顶栏和CSS偏移定位一次 |
| reload或跨文档back_forward | 原UUID与已保存滚动绑定一致才优先旧entry位置，0亦有效；不信新push继承的旧字段 |
| 用户输入、切页、切品种或其他历史条目 | 立即取消；缺失、撤权或超过5秒不强跳页顶 |

跨文档back_forward有纯集成覆盖，本轮实际浏览器重点为冷链接和真实reload；不据此扩大为完整跨文档历史链。无fragment的冷加载、查询型展开及追加／收起后的全部焦点保持仍单列，完整UX-03、T19、T24不勾选。

## 实现

URL解析仅接受当前origin、唯一市场page、闭集section与合法scope／品种，两族选择参数损坏或身份冲突即拒绝。DOM目标须唯一、可见、位于该身份详情内；解析和位置计算不触发滚动、存储、焦点、history或HTTP。

初始意图在首render捕获一次，在effect建立固定5秒截止。初次canonical替换只允许同entry／原hash／path、原参数值不变，添加此前完全缺失且合法的一族；不重启截止。已有读取未完成或本root可见图表模块占位仍在时继续等待，模块完成或最终错误布局后再计算。标记仅在原Suspense占位上，不增加DOM或改变图表尺寸；不是通用resize追踪器，不宣称覆盖所有后续绘图故障或用户展开变化。

滚动保存的三处原路径同时写`laicaiEntryScrollKey`，绑定当时实际entry UUID。新push预设的top不是完成阅读，不直接绑定；原生fragment换key时清除继承的滚动与绑定字段。刷新读取启动时快照，仅在导航类型、绑定和有限数值均合法时采用，不能用其他品种书签覆盖新链接。

## 离线与构建

新增115项：URL／DOM解析87、App初始恢复28。最终定向214项通过，另180项图表相关回归包含重叠范围，不相加。初始App19项中6项红测保留；清目录旧测试补明确指针取消和实际阅读滚动，仍保留原位置／hash／entry断言。React纯度检查发现render读取时钟后，已把deadline建立移入effect，没有关闭Lint规则。

最终生产build、ESLint、应用类型及E2E严格类型、相关11文件Prettier和diff检查通过；入口`index-B8K7eSSj.js`为1004.54kB、gzip285.58kB，CSS仍为151.67kB。既有体积警告保留，不推定首屏耗时或P95。仅测试准备在build后变化，生产dist未重建且SHA保持`272f941026180794c0cd19659b1620a10b7ff38f49aeddb1afd871ee141c2692`。

首次全量前端为5323通过／1失败／12条件跳过，原件`artifacts/market-fragment-frontend-full-20261021.xml`保留。唯一失败为`IncidentHistory.test.tsx`首项在`open()`的1000ms查询等待内仍显示懒加载占位，尚未执行其旧403／新响应断言，不能归因为本轮定位回归或已确定的资源故障。随后原文件不改阈值／断言的独立运行30项通过，见`artifacts/market-fragment-incident-history-isolated-20261021.xml`；单文件通过不替代全量结论。

业务合同测试仅补`beforeAll`预先导入真实`IncidentHistoryContent`，将本地首次模块转换从业务等待中分离；不mock内容、不渲染、不读取HTTP，不改生产懒加载或原1000ms／5000ms等待。独立加载边界7项保持原受控等待／失败／scope覆盖，和原业务30项合跑37项通过，见`artifacts/market-fragment-incident-history-prepared-20261021.xml`。这是测试准备修正，不是加载性能改进。

最后全量由唯一原句柄确认退出0：141个测试文件通过，5324项通过／12项条件跳过，326.99秒；原件`artifacts/market-fragment-frontend-full-final-20261021.xml`。115项新增、214／180定向与37专项均含于总范围，不相加。跳过的跨栈opt-in不计通过，本轮没有后端全量或PG实验。

## 实际构建浏览器

最终四宽40项通过，零重试、原35秒单项预算保持；输出为`artifacts/market-fragment-built-verified-20261021T082024Z-df2633b8510841bd9f832e5df2063af0`。旧24项保留隐藏读取、区间、展开、导航与阅读状态回归；新增16项覆盖股票／ETF冷链接及真实刷新、用户取消／403撤回，以及同entry继续阅读后的真实刷新。新用例只用Date Proxy固定日期，保留原生performance、导航记录和计时器，不注入导航类型。

冷链接先在document load完成、目标不存在时留住资料响应，放行后核验当前几何误差不超过2px。真实刷新前后核对document、hash、entry UUID和焦点；继续阅读场景实际滚轮离开原锚点，等待位置与UUID绑定稳定，再刷新回到该位置。取消与撤回分别保留5.25秒真实观察，不把浏览器正常滚动锚定当成App定位。

原核心布局五宽10项亦通过，输出为`artifacts/market-fragment-core-20261021T082218Z-32093bfc914246c3b196a966bd25966f`。两轮使用同一最终dist，API载荷均为封闭合成DTO，305宽仅为工程条件、不称真实320设备。

90张独立PNG分工逐张查看：原24用例48张、正向冷链接16张、新取消／entry16张及核心10张；没有将attachments副本重复计数，未发现确定的视觉阻断。四宽entry继续阅读位置为1420／1907／2955／3166px，真实刷新后均精确保持；股票冷链接误差最大0.40625px，ETF均合法页底夹限、不能称标题都贴顶。

## 原失败记录

原构建baseline目录`artifacts/market-fragment-built-before-20261021T074714Z-0d00ae61d5bb4134a2e4e1ab0bf2ef72`有12实际失败节点：8项正向在document load完成且目标尚不存在后放行资料，定位误差1160至3786px；另4项取消案例卡在403后的全局networkidle，属于测试同步失败，不能混作产品缺陷。原35秒预算未放宽，403同步改为精确响应及已显示的撤回状态，仍保留5.25秒真实等待和非零位置断言。

首个新构建候选目录`artifacts/market-fragment-built-20261021T075925Z-22355b4734a845ac9974847ff3417f3b`为36通过／4失败。三项因完整测试时钟替换performance而没有原生导航记录。另一项在首次冷定位后图表占位变为946×302画布，scrollY仍923、误差固定237.25px，尚未进入reload。原trace已独立核对，据此补布局等待标记；不把这项误写为entry绑定失败。

下一候选`artifacts/market-fragment-built-final-20261021T080904Z-857184b0277345969d21a3a7ff8c6d0e`为35通过／5失败。图表几何修复后，4项刷新仍因测试时钟没有原生导航记录失败；本地版本的`setFixedTime`同样先安装完整clock，官方[Clock文档](https://playwright.dev/docs/api/class-clock#clock-set-fixed-time)只承诺固定Date并保持计时器运行，不保证保留原生performance。另一旧用例在选择恢复尚未完成时直接程序滚动，未表达用户开始阅读；补真实用户输入，保留位置与历史原断言。测试日期适配不能伪造导航类型或放宽几何精度，旧24项Activity时钟不变。

以上原失败、截图与trace保留，不能用后续绿色改写。

## 资源与后续

浏览器使用封闭合成DTO及严格4174预览，阻断未知请求与Service Worker；不是实际API、数据库、Worker或上游采集。本轮没有数据库实验或SQL操作，旧真实来源证据保持原范围。

[独立复核](../artifacts/market-fragment-independent-review-20261021.md)核对原JSON／XML、资产长度与hash、924条GET和原工件未改。临时进程树由各自原句柄确认清零，4174无监听；六个日常进程精确UTC启动时点与程序路径均与基线匹配，不推定持续写入的业务库内容不变。仅此有限前端单元验收，不重载日常API／Worker，不升级0033库。

后续继续完成无fragment冷加载位置、查询型展开与追加／收起焦点；不能把纯被动布尔偏好当成请求意图或保存历史cursor。
