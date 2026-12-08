# 固定和注册策略历史阅读连续性验收

## 实现范围

采用[技术方案5.40](technical-plan.md#540-固定和注册策略历史的阅读连续性)的局部reader，不建立新请求框架。固定MA首三条常显、后页二十；注册首二十、预览三条。真正挂载从新首批开始，不重放旧页数；同Activity保留已核前缀，当前注册摘要仍重核并区分旧记录与当前信号。

目录保存独立查询意图；注册已读行预览和单条依据分别按发布／归档维度及不可变观察ID保存开态。偏好不保存事实、条数、游标或授权，quote-only重挂仍须主动请求历史。初始行情pending不创建临时策略读取，明确无行情或失败后仍保留独立入口。

固定历史核完整ViewContext与原as_of、跨页ID和游标，拒绝超本次limit、空continuation与终页后拼接，不把历史每条快照要求成当前快照。503只重试同游标；409保已读前缀但禁止续拼；403／404／坏响应只撤本家族，已取消的晚403不能伤替换reader。固定记录的输入截止仍来自匹配观察的实际依据，缺失不借报价截止补值。

App仍为唯一滚动owner，明确追加按钮贯穿请求、重试和末页；用户滚走、移焦、导航或隐藏取消原五秒补偿。读取收缩只在整个观察区确已越界时回中性标题；首次失败、撤权及缺失不发明定位。三个精简共享hook从实验抽出，实验行为另作回归，不因提取直接继承旧构建结论。

## 最终验证

本单元有限验收通过。最终前端全量6039通过／12条件跳过，158个文件通过／12个文件跳过，原会话退出0；[JUnit](../artifacts/strategy-history-frontend-final-20261021.xml)由独立复核确认保留此前5865通过及12跳过的全部用例，新增174项。此前6037通过的候选全量并非失败；独立检查发现历史刷新入口在摘要失效时可点击却不请求，另加两个真实红测后修正门禁，才形成最终6039版本。

最终构建2532模块，主JS为`index-Crcz2JbC.js`（SHA256前缀`393426ab`），CSS为`index-DxrKeDYP.css`（`1cc497c8`）；已有大块体积警告保留，不据此宣称性能达标。普通单元使用封闭合成数据，不访问来源、API、数据库或Worker。浏览器使用新自有严格4174及实际dist、闭合公共DTO，不访问日常5173。

同构建现有回归已终态通过，均零跳过／重试／flaky／报告错误；六套原会话整体退出0，各自直接进程退出0、Job后代为0，前后十份dist与十一份生产源码摘要保持。

| 实际执行范围 | 通过项 | 原始报告 |
| --- | ---: | --- |
| 新策略历史四宽 | 32 | [JSON](../artifacts/strategy-history-reading-final-20261021T144312Z-7c79c9ff92624b86991b7195d8712843/playwright/results.json) |
| 实验阅读 | 28 | [JSON](../artifacts/strategy-history-reg-experiment-20261021T141958Z-74837e9a50454b90814a767cb7f83691/results.json) |
| 原实验12个用例×四项目 | 48 | [JSON](../artifacts/strategy-history-reg-experiment-legacy-20261021T142124Z-30890e6072a54420bfe75624ca2eaa3b/results.json) |
| 股票独立查询阅读 | 20 | [JSON](../artifacts/strategy-history-reg-stock-query-20261021T142214Z-2a63227a411d445f85284fec6b1f5ad7/results.json) |
| 自动观察运行信息 | 20 | [JSON](../artifacts/strategy-history-reg-collection-20261021T142354Z-e3fb4567e7844c0e8d3c75443f614d0d/results.json) |
| 股票核心五宽 | 10 | [JSON](../artifacts/strategy-history-reg-core-20261021T142600Z-29f4fbc1ba77468f89c79817b3f9f5ee/results.json) |
| 原市场四宽 | 56 | [JSON](../artifacts/strategy-history-reg-market-20261021T142627Z-f23313c7e166417e90aa06ee682adac6/results.json) |
| 原策略离线三宽及失败分支 | 7 | [JSON](../artifacts/strategy-history-reg-strategy-legacy-20261021T141534Z-f7fe7c708dd742b0a39fdc2aa2f42dbd/results.json) |

八组共221个执行项：新32＋原182＋原策略7；48项并非48种新增业务，普通单元与浏览器也不相加。新32原会话退出0，[进程回执](../artifacts/strategy-history-reading-final-20261021T144312Z-7c79c9ff92624b86991b7195d8712843/run-receipt.json)记录Node22072直接退出0、Job后代0，终态为2026-10-21 14:44:58 UTC，JSON计时104.924161秒。最终全量ESLint、定向格式及严格TS检查通过。两轮浏览器准备／封存修正均未改生产源码或dist，不能反向抹去其原失败。

最终32份proof与runner联合通过；64张原PNG尺寸／字节／摘要及445次实际资产下载匹配十份dist。992份计划GET不等于实际收到：980份实际HTTP响应中944份成功体摘要匹配，另8份403／8份409／20份503明确只收实际头状态、未请求正文；其余12份计划响应逐项对应实际requestfailed，不冒称已收。Activity四项用合成65秒时钟，其余保留原performance／导航／计时器；不能作为正常后台运行或接口SLA证据。

四宽真实滚轮均为可信−480，释放前阅读线和整个可视区仍在历史内、原聚焦控件完整位于视口下方；完成及测量均在原五秒内，超过5250ms后scrollY仍无变化。深处刷新只有固定／注册旧位置均超出新整个历史时回中性标题；冷来源新document／entry仍优先。没有缩小滚轮、增加占位或延长原期限。

## 视觉与资源复核

新64张原图分工逐张查看：固定三流程24、目录／注册／Activity24、滚轮／深位置16，均未见新增横向溢出、金额日期截断或浮层遮挡。另实际查看原策略9、核心五宽10、实验四宽代表8及市场股票／ETF四宽代表8，共99张，不宣称全部367张原PNG均目视，也不把96个市场附件副本另算独立图。

截图是各流程定位后的视口，不是全部初始首屏或整页：手机新首三条的追加按钮可自然在屏外；注册依据图只拍到中段；quote-only四图在reload后页首，屏外授权按钮由实际断言而非该图证明。滚轮读区表格的窄屏部分列沿既有容器横滚，不能称所有列同时可见。305px为工程伴随视口，不冒称实际320px经典滚动条环境；原图表双行导航第一行的顶栏遮挡仍待独立优化。

独立复核14:47:23 UTC、主复核14:49:43 UTC确认本轮预览／runner已退出，4174无监听；原8000／5173／15432仍分别归24964／33476／35352。六个日常进程的原生UTC七位启动时间及可执行路径逐值保持，十一份生产源码和十份dist的各自冻结摘要未变。未访问SQL，不据进程身份声称正在运行的日常Worker使全库业务指纹静止。

## 红测及测试准备记录

- [固定历史初始红测](../artifacts/strategy-history-fixed-red-20261021.xml)：7项中6失败，实际复现重挂保留23条、三类拒绝残留旧三条、503更换焦点控件及初始布局缺少pending标记；Activity保持的一项原行为通过。
- [注册历史初始红测](../artifacts/strategy-history-registered-red-20261021.xml)：6项中5失败，覆盖重挂分页、控件及开态；quote-only明确请求门禁原已通过。
- [协议红测](../artifacts/strategy-history-protocol-red-20261021.xml)：原153项通过，新增45项中20失败／25通过，修后198项通过。
- [固定API初始红测](../artifacts/strategy-history-api-red-20261021.xml)：29项中26失败；仅limit三却收四是一项现有行为缺陷，其余是新聚合export不存在，不能称作25个已发生漏洞。独立审查后另以[两个空continuation红测](../artifacts/strategy-history-api-empty-next-red-20261021.xml)复现真实wire不可能的空后页，修后63项通过。
- [几何红测](../artifacts/strategy-history-geometry-red-20261021.xml)：95项中16失败，原App46项均通过；修后增加负例，相关九文件498项通过，旧断言和预算不变。
- 名含`fixed-lifetime-green`的首次组合实际22通过／3失败：新测试误写摘要路径为`/releases/.../summary`，改为已有真实`/market-strategies/{release}`后通过；不是产品改接口。名含`fixed-lifetime-final`的下一组合32通过／1失败是新断言误要求React点击回调没有event参数；改为验证确实调用一次，保留原请求数与禁止旧context续拼断言。
- 旧dist首次浏览器启动因grep误加起始锚点而无匹配用例，未进入产品测试，已确认Node退出1、Job后代0并留档。仅修启动器筛选后，真正旧构建单项红测已读首3、后23及品种B首3，返回A仍为23而非3；尚未走到reload，不扩大红测范围。原五秒／断言期限没有加长。
- 最终构建的新32项[首轮](../artifacts/strategy-history-reading-final-20261021T141101Z-4678c9eb973349f4ad7162e1d7c8ff1f/playwright/results.json)12通过／20失败，原工件保留：其中16项的新夹具把注册目录／历史context写成含冒号的非法token，生产解析器正确拒绝，尚未走到各自目标业务；四项滚动用例的首三条太短，真实向上滚480px后已离开整个历史区，未满足自身前置，尚未核验五秒补偿。另发现未展开的空实验目录也写错合同名、时点键并遗漏simulation_enabled，不能用无关区块的坏底座验收。只校正测试准备，不放宽生产校验、期限或核心断言；新夹具经真实getter／parser纯内存校验，滚动前真实展开原三条依据，新增释放前后整个控件完全离屏及整视口仍在历史内的断言，不添加CSS或虚构占位。
- 修正夹具后的[第二轮](../artifacts/strategy-history-reading-final-20261021T143209Z-22351577eb9b4ed1946bd82df6ef9216/playwright/results.json)实际24通过／8超时，Node退出1、Job后代0；八项均为四宽目录与注册预览。trace确认正文和截图已经完成，封存器却等待应用不消费的非成功响应体：目录503，历史409／503及摘要403／503，直到原35秒超时才结束。八份proof仍自记passed是封存器错误，不能覆盖runner的失败，也不回写旧工件。仅修证据采集：非成功HTTP保留实际路径／query／状态／收到时点，明确`body_capture=not_requested_non_success`且SHA为空；计划响应摘要仍单列，绝不冒充实收错误体。成功API和资产仍要求实际字节摘要，封存还须核runner状态及错误数，不延长期限或削减正文断言。
- 原策略七项首轮四通过／三失败：返回后单条依据已按新被动偏好恢复展开，旧测试再次盲点击反而收起；trace确认点击前已有`open`。仅移除这一次点击，保留其后的原展开断言及首次主动展开操作，精确逆替摘要可还原旧spec。随后独立新运行七项全通过，原期限与其他断言不变；九张原视口图已逐张检查，不冒称默认首屏或全文都在一图可见。

## 交付边界

本轮没有后端、迁移、依赖或来源／金融许可变化，不访问、升级或切换日常0033及其API／Worker。封闭DTO页面重放不是正常API／Worker联验或真实来源采集。ETF分配历史、305图表导航既有限制、完整UX-03／T19／T24及持续运行仍分别待验，不能以本模块测试数量代替产品完成度。

实际复核范围、关键摘要和原进程句柄见[独立审查记录](../artifacts/strategy-history-independent-review-20261021.md)。
