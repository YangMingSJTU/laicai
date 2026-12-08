# 无锚点入口阅读恢复验收

## 实现范围

为明确指定品种、真正不含fragment的市场入口恢复阅读位置。App继续统一拥有恢复意图：可信同entry刷新位置优先，其次使用同scope／品种的会话区块与offset；没有有效记录则保持默认。空`#`、未知／损坏锚点和冲突身份不能降级使用旧记录。方案见[技术方案5.36](technical-plan.md#536-无锚点入口的阅读恢复)。

初始URL、UUID、合法会话locator与刷新位置在首次状态初始化捕获，effect建立原5秒截止。canonical只可同entry补齐此前缺失的合法选择命名空间，不变原参数／hash、不延长截止；用户输入、切页、切品种、新历史条目或模式变化取消。等待本品种已有读取和可见lazy图表占位结束，再按唯一合法详情和当前布局计算一次；目标缺失／撤回／超时不回退页顶。无新请求、存储协议、后端、迁移、依赖或来源许可。

## 离线证据

新纯函数专项106项，原fragment87及reading56保持，共249项通过，原件`artifacts/market-startup-position-final2-20261021.xml`。新API拒绝空href，正确区分没有fragment与空fragment；定位计算无滚动、history、存储或HTTP副作用。首轮两项失败分别为新API的空输入边界和jsdom缺失scrollingElement模型，原件保留，不称实际产品故障。

旧App下新增集成35项为14失败／21通过，原件`artifacts/market-startup-app-before-20261021.xml`；前后App SHA均为原`c8a3f6dab6d34d84147b8b9b08bad35424e748de317dd22c6e2dd26988fb037a`。失败覆盖无恢复、可信刷新／0未恢复、临时布局覆盖旧locator和最终几何未应用。候选首轮因jsdom未设置clientHeight仍有14失败，单列为环境模型问题，见`artifacts/market-startup-app-candidate-20261021.xml`；仅补实际视口高度并恢复descriptor，未改几何预期或等待阈值。

最终新增集成36项及原锚点／阅读／history71项共107项通过，见`artifacts/market-startup-app-final-20261021.xml`。另加的正例确认无会话locator时，可信reload仍待root／lazy布局就绪后恢复3500px。上述专项有重叠，不与后续全量重复累计。

合并8个文件定向356项全部通过，11.96秒，原件`artifacts/market-startup-offline-final-20261021.xml`；其中142项新增为106项纯函数与36项App集成，原214项保持。

最终全量由原句柄确认退出0：143个文件通过、12个条件跳过；5466项通过／12项条件跳过，337.30秒，原件`artifacts/market-startup-frontend-full-20261021.xml`。定向和新142项均包含于全量，不相加；跨栈opt-in跳过不计通过。本轮没有后端或PG实验。

生产build、应用类型与ESLint通过，入口`index-3KJklOxq.js`为1006.56kB、gzip286.20kB，SHA为`a338ccf2e0597b6777120526765af760bff226748ca8756ebba4d8f78eb00e94`。CSS仍为`index-Al7s2V2P.css`的151.67kB，没有布局或依赖变化。既有体积警告保留，不以包体或测试时长冒称页面性能达标。

两份E2E按Node22使用的ES2023类型库严格检查通过，相关六文件Prettier、E2E ESLint及diff检查通过。初次手动命令仅给ES2022库，未识别Node侧`toReversed`；补正确类型库后通过，未改应用ES2022配置、代码、几何阈值或测试断言。

## 旧构建浏览器基线

`artifacts/market-startup-built-before-20261021T085255Z-ce5e696105da42d8af8b00275a17b09f`运行旧入口`index-B8K7eSSj.js`，SHA为`272f941026180794c0cd19659b1620a10b7ff38f49aeddb1afd871ee141c2692`。新增16节点为4通过／12失败：股票取消／未知hash四宽通过；股票实际reload四宽分别偏离1294／1781／2348／2518px，2px断言失败。ETF八节点尚未进入恢复断言，因未发布占位也有`#market-experiment`而使缺失判断失败；不能与股票真实定位失败混算。

仅把ETF门禁限定为匹配身份的`.published-market`内目标，保留阅读区块、真实滚轮、原码、48px offset与全部2px断言；原40项字节不变。随后在同一旧dist单跑ETF八节点，`artifacts/market-startup-etf-before-20261021T085903Z-e720442af47e480e81f114824dd1527c`为4通过／4失败：取消／未知hash四宽通过，实际reload偏差1358／1533／2280／2383px。两轮都有独立原trace，不改写首次夹具失败。

## 新构建浏览器

四宽56项零重试通过，输出`artifacts/market-startup-built-20261021T090212Z-0cbd1677f5f54a559d36ef929070314c`，原35秒单项预算和2px精度不变，整批预算随新增16节点有界增加。新16项用原生performance／导航记录／计时器，仅Date代理固定测试日期；每例三个真实文档，不写入伪造偏好或导航类型。先真实展开依据、滚轮阅读并等待entry和会话记录稳定，再分别验证reload同UUID／原位置、新导航新UUID／同身份locator；每次资料门禁均在document load完成后才放行。

新16项32张独立截图已逐张复核，原码与展开状态保持；取消／未知hash分别有5.25秒真实观察。原40项包含Activity、导航、偏好和显式fragment回归，源码前缀SHA仍为`76adaa2a6370b47553dde44337c6c32eb117c8862c6706b6a1c541f24dac322e`。它们是在新dist下重新执行，不把旧工件重标为本轮证据；305宽为工程条件。

首次核心五宽10项通过，输出`artifacts/market-startup-core-20261021T090609Z-57a2b872d3cd428bb939593ba1451abc`。目视发现1280宽详情截图可能早于导航高亮的requestAnimationFrame更新，保留原图；核心用例仅补“日线走势”实际`aria-current`就绪再截图的断言，不改生产或原布局／金额／画布阈值。最终截图另批验证，不以首批截图证明高亮已经settled。

补断言后核心五宽10项再次通过，输出`artifacts/market-startup-core-settled-20261021T091316Z-c8549a7310b444dfa2cab3da1d246641`。最终10张图逐张检查，五宽详情均高亮日线，完整图、金额与自然换行保持。最终截图复核为原40项80张、新16项32张及此批核心10张，共122张；首次核心10图单列、不重复计入。

## 资源与后续

所有临时浏览器进程树由各自原句柄确认退出并清零，4174无监听。六日常进程的精确UTC启动时间与程序路径均与基线匹配；没有执行SQL、不升级或切换0033库，不推定自然运行中的业务内容不变。[独立复核](../artifacts/market-startup-independent-review-20261021.md)核对原JSON／XML、资产和GET边界，保留两次旧dist红控及首批核心截图。

本单元只修改前端恢复与测试，日常API／Worker不重载。实际构建使用封闭合成DTO，不代表正常API／数据库／来源链路。查询型历史展开和追加／收起后的焦点仍单列，完整UX-03、T19、T24保持未完成。
