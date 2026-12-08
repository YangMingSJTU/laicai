# 单品种价格指数视图验收

## 状态与范围

当前：有限验收通过。依据[方案](price-index-view-plan-20261023.md)，本轮只交付演示、ETF及股票三入口的原始价格／起点100刻度切换，不等于跨品种、总收益、账户NAV或完整MKT-04／T19。

纯前端绘图变换，不改后端、迁移、依赖、HTTP DTO、来源或金融许可，不升级／重载日常0033 API及Worker。浏览器使用封闭合成DTO，不冒充真实来源或正常API联验。

## 实现与生命周期

`price-index.ts`以父范围首条已准入正收盘价定基，`100 × close / basis`不预先舍入。原价完整MA先预热，再同基转换，最后同窗切片；null保留，关闭研究／均线不产生隐藏MA。坏首价不寻找替代基准，非有限转换及非零下溢整体不可用，仍能切回原价，不补零或沿用旧指数。

PriceChart外层唯一刻度状态不进原raw身份；三父页用纯footer插槽同步图例，加载／空／失败保来源说明。指数轴、series、提示及aria明确价格指数、两位显示；基准原价另保原币种，常显“不含分红、费用及持仓”。主报价、成交额、来源日期及停牌元数据不变。

同一已挂载图表切刻度／平移不重新定基；Activity及等内容重核保窗口与刻度。股票本地换范围保刻度、复位窗口。ETF换范围／新上下文沿原pending真实卸载，重新挂载默认原价，再本地选择指数；不为保偏好保留旧图。真实卸载不持久化模式或绘图坐标。

## 自动测试与原件

- 旧UI真实红测6项为1通过／5失败，缺少刻度控件及footer插槽；未用缺export制造产品反例。见[红测](../artifacts/price-index-component-red-20261023.xml)。
- helper44项通过；首轮7项失败是新参数化测试解包错误，原件保留，不算产品红。见[helper最终报告](../artifacts/price-index-helper-final-20261023.xml)。
- 首轮定向12文件333项通过，保留原键盘首Tab进入放大按钮、旧mock不动；新跨父页准备错误与组件候选失败均留档。见[首轮报告](../artifacts/price-index-targeted-final-20261023.xml)。
- 实际浏览器发现原价提示裁切后，新增原价无状态元数据回归真实红26项为25通过／1失败，再统一提示边界。修后[定向334项](../artifacts/price-index-raw-tooltip-targeted-final-20261023.xml)通过，原39268正常退出0。仅强化旧停牌测试两个参数例的4条过期raw样式期望及新指数回原价期望，原case名称、值、MA、symbol和期限保持；未通过屏宽分支迎合旧断言。
- 提示修正前的完整候选原91695正常退出0：6499通过／12条件跳过、185文件、控制台220.54秒；[原件](../artifacts/price-index-frontend-final-20261023.xml)保留，不重标当前最终。独立XML核6511节点，旧6438多重集全保留、恰新增73项、12跳过不变。SHA `dd70bbfaa0073b77932b2d268253219e9ee6ae0da603f107b93d3bebaa3aa6bd`，XML根224.6438879秒另记。
- 最终完整前端原71990正常退出0：[最终JUnit](../artifacts/price-index-frontend-final2-20261023.xml)为6500通过／12条件跳过、185文件、0失败／错误，控制台176.23秒。独立核旧6438节点多重集全保留，恰新增74＝44纯数学＋26组件＋4调用方，12跳过不变；上述获批样式断言强化另记，不声称旧全文未变。SHA `70ae8e9ae0e38f891c0057fb6427c2fae44f56943b321af1a94d2fc532e46282`，XML根183.086639秒与控制台分开。未启用的资源型跨栈测试不计实际PG通过。
- 类型、ESLint及格式定向检查通过。独立审查核首基准、完整MA、失败回原价、状态身份和三父footer；纯内存复算2824个夹具数值无舍入冲突，不冒充浏览器通过。

## 正式构建

提示修正后的原进程63289正常退出0，2534模块，10个dist文件。原57220候选与前三次浏览器原件的旧dist不重标为最终；仍有大于500KB的chunk警告，未调阈值或宣称性能达标。

| 实际构建文件 | SHA-256 |
| --- | --- |
| `assets/index-BbP0e2Xi.js` | `a6a133ca1ea2494f6821e9947f409838760a087982f7c89d6f2e041cc6c1f355` |
| `assets/index-CdpUsbpf.css` | `ee00c59e62cfd50a877644ed88596c2ab9a013b4610290d9bed955e41a0017ba` |
| `assets/PriceChart-Bu6NNje4.js` | `90f97edc271501eaae8a6f20ed4fa9111cce7ad2a8c4b6d6982c32d593532068` |

## 浏览器与端口准备

首次[owned runner原件](../artifacts/market-all-range-price-index-final-20261022T165158Z-43ec8f92e06f45a799805d461fa03f53/run-receipt.json)在执行测试前，Vite监听4174收到EACCES。直接进程47476 poll／wait均1，Job为0、未强停，源及dist保持；不算8项实际执行。只读原生检查发现外部LZTray进程17168持有4174 Bound／CloseWait socket，连接本机7890，不属于本项目；系统端口排除仅50000–50059。没有终止该程序或修改代理、安全及系统端口设置。

改用预先核空闲的4184，只调整离线测试origin来源：默认仍4174，显式端口仅接受规范4100–4199，固定127.0.0.1；每套配置的CLI端口、baseURL及就绪URL一致。精确origin拒绝未知HTTP／WS、strictPort、fresh server、禁止复用及各套原期限／并发不变。新套及status／all／window／fund为35秒、两worker、global410秒；core原30秒单worker、market原35秒单worker，二者global为0，父runner均420秒，不伪称统一global期限。此次端口plumbing涉及七套spec／config，不能继续声称全部旧e2e字节未改；数值与业务断言保持，旧all控件数量强化另见下文。

第二次[原件](../artifacts/market-all-range-price-index-final-20261022T170103Z-0b87ec5df4b3474093f8d84f1f3eb870/run-receipt.json)已正常启动4184，8项均在新fixture准入阶段报CONNECTION_FAILED／JUnit error，未到产品页面。原因是`Promise.all(versions.map(admission))`并发替换同一Node全局fetch；改新脚本为逐版串行并核finally恢复，没有改产品、数值／UI断言或期限。旧纯列表只验v0，此前“两版本”口径已纠正；修后纯准入才真实逐一验v0、v1。原1168 poll／wait均1、Job0且未强停，源与dist保持，不能把准备失败写成产品网络问题。

第三次[原件](../artifacts/market-all-range-price-index-final-20261022T170252Z-01855b796bbb4858b1ef08c2d6453f92/run-receipt.json)为4股票通过、4ETF失败。三宽是新测试误以同上下文概览刷新必重读bars；源码与实收请求均为overview一次、bars零，已精确修正期待，同DOM／窗口／模式断言保留。305px则是真实原价提示left=-29、日期和名称被裁，root与独立reviewer实际看图确认；修复所有PriceChart提示confine＋100%宽／border-box／自然换行，不改价格、轴、MA或字号。这是对原价提示保持约定的必要UI修正，不是只修测试。原49956 poll／wait1、Job0、未强停，源和旧dist保持。

第四次[原件](../artifacts/market-all-range-price-index-final-20261022T170855Z-474b968decd441ed886314ca589c437c/run-receipt.json)已用最终dist，7通过／1失败：305ETF完整320点压在约155px绘图区，目标内点2025-08-27被鼠标整数像素映射为08-28；实图价格指数／MA与完整提示正确。新测试改在密集完整区间预先选择可明确命中的端点，继续独立核日期、价格／MA与完整几何，不读提示倒推期待值；局部内点、起点100和股票停牌点检查保持。原16912 poll／wait1、Job0、未强停，源与dist保持，不算最终8通过。

旧102首轮原33734先通过停牌4项，随后all-range8项停在旧局部工具数量4，因本轮新增2个刻度按钮实际为6。仅将旧期待更新为6并新增六个名称的精确集合，全部六个按钮继续逐一核44px、命中及完整文字，parent范围5个不变；数值／流程／期限不改。独立逆替后精确还原端口接线版SHA。失败[原件](../artifacts/market-all-range-index-all-final-20261022T171546Z-cc527137ddd142a08819963d0ed9dc57/run-receipt.json)direct50208 poll／wait1、Job0且未强停保留，不再声称旧e2e只有端口改动。

## 当前正式浏览器结果

为统一全源版本，旧控件期待适配后再跑新8：原8453正常退出0，[当前runner](../artifacts/market-all-range-price-index-final-20261022T172025Z-a15e34847ff646f2971eaee6dcacec2a/run-receipt.json)为8通过、无重试／跳过／flaky／错误，24.895029秒。直接2568 poll／wait均0，Job为0且未强停；878源与10dist运行前后及独立检查保持。原171426的8通过留档，不把其旧全源图谱重标当前。

独立核8proof为passed、seal errors0：272计划／实收HTTP精确闭合，236成功含实际响应body SHA，36非成功仅headers／null SHA；56次实际资产下载匹配当前dist字节。44个实际hover点、40个非null MA、8个起点100独立复算；6个密集末点在hover前选定、整数坐标误差0，非从提示倒推。局部切换／平移零额外GET、自然wheel、原生键盘／窄屏触控、Activity、真卸载与撤权实际阶段均闭合。新8没有native reload，不补称该能力。

16张当前[原图](../artifacts/market-all-range-price-index-final-20261022T172025Z-a15e34847ff646f2971eaee6dcacec2a/playwright/browser)逐份核SHA／bytes／IHDR：15张与此前已亲看原件完全同字节，唯一平板ETF指数图已重新view；总1,097,078字节。四宽两品种的日期、画布、双按钮、完整价格／MA或停牌提示和指数基准说明均可读，305px旧raw提示left29与chart对齐，不再为-29。截图是程序定位的图表viewport、tooltip仍可见，不是默认首屏／全页；顶部主报价未完整入镜，股票完整成交额只在桌面／平板图内，手机不冒称拍到。金额原值另有DOM及水平几何核验。

当前JSON SHA `7dc95f436ac4a50b10cb46cb56bcc21ba4af64c94441008fcfc383866f8af03f`，JUnit `fe6a86abe38a7ad63026e166a1dd95f65d09f8fd438c91a3d9f12699a8d9df3c`，receipt `b3495a39b8de183a0fdeefa81f60403b66dced670f29ef7fb2310cdb6a2d5c12`。这些是封闭合成DTO实际浏览器及构建资产证据，不是正常监听API／真实来源原始DTO链路。

原40344正常退出0，同构建旧六套102项全部通过：

| 套件 | 当前原件目录（均在artifacts/） | 项数／直属PID | Runner秒 |
| --- | --- | --- | --- |
| 停牌 | `market-all-range-index-status-final-20261022T172137Z-10bb9e855cbb4824b77e6c331c73e146` | 4／20236 | 11.106577 |
| 全部区间 | `market-all-range-index-all-final-20261022T172149Z-6e6c8fb701824360b15f617e2e89ea12` | 8／38404 | 19.319129 |
| 局部窗口 | `market-all-range-index-window-final-20261022T172209Z-0bf9a5711b174c3fab90f40f86283aee` | 8／13736 | 15.592398 |
| 核心布局 | `market-all-range-index-core-final-20261022T172225Z-875153a000a946df81d2f9cdbf25415a` | 10／25496 | 18.062332 |
| 基金资料 | `market-all-range-index-fund-final-20261022T172244Z-2ed11ec187a243779734229815011281` | 16／49312 | 23.164455 |
| 市场交互 | `market-all-range-index-market-final-20261022T172308Z-058106214f9e416eb62402cd92a383a5` | 56／26652 | 249.927390 |

六套无失败／跳过／重试／flaky，每节点单次结果，直属poll／wait均0、Job0、无强停；878源／10dist前后及独立核验均与当前new8完全相同。六套Runner时间和337.172281秒不是串行墙钟；原执行段17:21:37.846967–17:27:19.085637Z。全部旧期限保持，未因运行长而扩大预算。

独立核97机器proof、5份首屏geometry、198原PNG。188 PNG匹配原协议SHA／bytes／IHDR；core10原协议无图片摘要或实际下载字段，只核原文件签名／存在及资产map，不补造。其余1048实际下载匹配dist，904响应记录为816成功实收hash＋88非成功headers-only，计划／实收闭合；core／market另有1507 GET日志，不混称响应bodyhash。512工件审前后不变。root另实际查看四张旧代表原图：桌面股票核心、手机ETF缩放、手机基金默认核心及股票返回位置；无新增视觉阻断，不声称目视全部198图。最终覆盖为新8＋旧102＝110浏览器节点，16新图及4旧代表图。

## 资源收尾与限制

17:31:40.0630287–17:31:42.5681563Z[原生最终核验](../artifacts/price-index-resource-final2-20261023.json)及独立17:34:16.7664721–17:34:18.2751743Z复核：六日常PID、完整100ns UTC启动时间／路径和三监听owner匹配基线；4174／4184／8046无监听，14直属测试PID均不在。14份原receipt SHA及清理字段保持，5失败／2中间通过／7最终通过原样分开，全部Job0且无强停。外部4174占用程序未被终止或接管；无监听不等于端口可绑定。

最终资源JSON SHA `035b0a5cb8d9fd4e710d72524fcc55c5dc4e6f7b1be63da3b68671ea91e6775f`。首份资源候选把字符串与PowerShell自动解析的DateTime比较，错误产生六个false；其原启动时间／路径实际与基线逐字一致，原件保留。最终重新采样、按UTC ticks精确比较，不经丢精度字符串转换，没有重启日常进程。PID缺失不倒推正常退出或后代清理，后者由原Job回执证明；未做SQL、HTTP或业务库全指纹核验。

## 保留待验

跨品种叠加、权威缺数日历、分钟线、性能、多日稳定和完整MKT-04／T19仍分别推进。日常0033未切换到当前0040代码；端口／进程核验不等于日常业务库全指纹或真实采集成功。
