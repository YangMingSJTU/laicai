# 七类被动详情展开恢复验收

## 结论与范围

按[技术方案5.44](technical-plan.md#544-被动详情展开状态的恢复)完成七类纯阅读开态：股票日线／资料核查计划、查询行原始字段／整批依据／各轮页证明、注册观察本次上下文、空实验数据门槛。最终6294前端通过／12条件跳过，同构建新16及原214浏览器执行项通过；40张新／代表图实际逐张检查，临时资源及日常身份已独立核验。本单元结案。

生产只改现有偏好协议和五个详情组件，共六文件；无CSS、App位置owner、API、后端、迁移或依赖变化。不启动来源、数据库或Worker，不切日常0033。保存的是bool，不是事实、cursor、旧上下文token、页数或许可。

## 身份与行为

沿用scope／品种Provider及每身份64键、最多100身份限制，坏存储不影响当前页面。规范键、位次及有限页号不接受宽松转换，未知键不持久化。三类静态说明不绑定实时结果；查询行绑定snapshot＋位次，整批依据绑定snapshot＋receipt，页证明绑定receipt＋轮／页。同快照新收据只复用行开态，不借用旧收据依据；新快照三类均独立。

注册上下文按精确release／归档筛选记开态，每次显示当前合法取得的上下文，并不恢复原token或as_of。子开态不能开启外层查询、取得目录许可或创建账户；撤权／过期／失败仍遵原reader合同。目录保持默认紧凑，目录内列表依据不纳入这七类；不声称全部市场details都跨刷新保持。

## 红绿与单元检查

[协议红测](../artifacts/market-passive-details-protocol-red-20261022.xml)59项中50失败／9通过；失败包括新增合法键尚未准入，不能解释成50个产品故障。[组件首准备记录](../artifacts/market-passive-details-integration-red-20261022.xml)含夹具时钟、路径及阶段错误，不能称七类产品红；[修正后红测](../artifacts/market-passive-details-integration-red2-20261022.xml)才是七类均已取得目标内容、重挂后开态丢失的7失败。

[最终全量](../artifacts/market-passive-details-frontend-final-20261022.xml)原28405 exit0：6294通过／12条件跳过，178文件、6306节点，零失败；SHA-256 `a3ddba28430019672d483909b1ebd37b172625d6b8854db0448a3d7af4867114`。旧6211节点多重集全部保留，恰增59协议＋36组件测试，12项skip集合相同。控制台165.43秒与XML根170.8602625秒分别记录。[协议定向161](../artifacts/market-passive-details-protocol-green-20261022.xml)、[最终冻结组件36](../artifacts/market-passive-details-integration-final-frozen-20261022.xml)及[原组件201](../artifacts/market-passive-details-original-components-green-20261022.xml)均通过，是全量重叠子集，不相加。

构建原30556 exit0，2532模块／10dist；主JS `index-84UBTuCf.js`／`7e853b8bbf4968936cb43f3f1cb6da27c779dca68b95d097dc296240ce85ed16`，CSS仍为`index-ZZ_WaPaE.css`／`0a2bc22c5fc66313d384f9d972c428f42ec4591e146cb15d013c0799fe91fc7c`。大包警告保留，不计性能达标。全量ESLint原82039 exit0，新增浏览器strict TypeScript、相关Prettier及launcher Ruff均通过。

## 旧构建真实对照

[首浏览器准备失败](../artifacts/market-passive-details-passive-before-20261022T122324Z-2150242753fe44289851daafea73ba5e/run-receipt.json)未出现canvas：新合成fixture误用能力reason_code，UI正确拒绝日线，不算产品红。仅新fixture修为现有生产闭合集值，不改能力门禁、旧测试或期限。

[随后唯一真实红](../artifacts/market-passive-details-passive-before-20261022T122503Z-0a4d1f1ccd414749b6752810be27d5cd/run-receipt.json)原25986／Node31032 exit1。固定旧JS `index-DQyNME_k.js`／`872baf5d76596a48c13911c1f07f46f03102f39ed411ab31aedc07cbc91cc47e`及相同CSS，图表存在、真实点击3月、双计划已展开，stock-sources locator和同entry scroll均已保存；真正reload后文档UUID改变、navigation为reload、entry保持，但双计划open均null，原6秒开态断言失败。22计划对应22实收200正文摘要、14资产下载，无拒绝请求／pageerror；2原PNG与失败附件保留，原进程退出／Job后代0且无强制终止。

## 新浏览器与证据边界

[最终16项](../artifacts/market-passive-details-passive-final-20261022T122731Z-2a65b1342ce746acb336c2e176179500/run-receipt.json)原8482／Node2532 exit0，28.820秒，Job后代0，无强制终止。四流程×1440／1024／390／工程305，JSON／JUnit均16通过，无skip、retry、flaky或错误。16proof、32原PNG已核字节摘要／尺寸；612计划对应612实际响应，604个200实收body哈希、8个非成功响应仅实收头／状态，336资产下载匹配固定dist。24生产源、18浏览器源／配置与10dist前后及当前一致。

股票双计划在250ms响应延迟下保持真实reload开态，同entry及locator位置分别回到2888／3416／4789／5293；3月区间、Activity同DOM、焦点和事实读取次数保持，查询GET为零。返回后用户真实wheel滚走480px，原native时钟五秒之后仍不回跳；这是恢复后阅读不回跳证据，不单独证明wheel取消了仍pending的恢复器。

查询重挂只读新首5条，同快照新收据／新快照的三类开态隔离；注册上下文按release／archive隔离且token不落存储；空目录先核新结果，403后503不复活说明，明确重读200才可再次显示。均为封闭合成公开DTO、实际dist浏览器，不是监听正常API或真实来源联验；305只作工程伴随，不冒称实际320设备。

截图按真实镜头解释：reload图刻意捕获资料pending阶段，部分核查计划在镜头外；before图也不保证两计划同时可见。因此双计划恢复及最终位置依据原DOM断言、文档身份和逐阶段几何，不从PNG文件名推定；当前pending不显示旧成功事实。原scrollIntoView镜头还可能让标题进入固定顶栏后，不作为新锚点无遮挡或全部核心同屏证据。

## 原交互回归

原50227整体exit0；原spec／config及其期限均未编辑，八套各单次、零skip／retry／flaky／错误，原poll和cleanup wait均0、Job后代均0，无强制终止。JSON与JUnit逐节点核230＝新16＋原214；24生产源、18浏览器源／配置及10dist跨九套和当前逐项相同。

| 原回归 | 实际执行数 | 原始回执 |
| --- | ---: | --- |
| 股票查询 | 20 | [receipt](../artifacts/market-passive-details-stock-query-final-20261022T122823Z-b5295af1e56c465eb71e4a517d3c8080/run-receipt.json) |
| 自动观察运行信息 | 20 | [receipt](../artifacts/market-passive-details-collection-final-20261022T122950Z-da1c9228e6304b3cad1270a9f537e2ed/run-receipt.json) |
| 所选实验 | 28 | [receipt](../artifacts/market-passive-details-experiment-final-20261022T123139Z-49392501b5c84656aeb997fe4d91869d/run-receipt.json) |
| 固定／注册策略历史 | 32 | [receipt](../artifacts/market-passive-details-strategy-final-20261022T123244Z-45bc8a99ae204da6a08c6651d7c31e95/run-receipt.json) |
| ETF分配历史 | 32 | [receipt](../artifacts/market-passive-details-fund-final-20261022T123404Z-03bf4ba2e11a411bbd2690df11279b2f/run-receipt.json) |
| 市场Activity／阅读恢复 | 56 | [receipt](../artifacts/market-passive-details-market-final-20261022T123505Z-7ae439a3fc4a4b0baac55717d626b898/run-receipt.json) |
| 股票核心区 | 10 | [receipt](../artifacts/market-passive-details-core-final-20261022T123913Z-728e401c37544795b19b30daa88fbde6/run-receipt.json) |
| ETF长公告版式 | 16 | [receipt](../artifacts/market-passive-details-fund-layout-final-20261022T123932Z-72623dd9e9c84446b55a710a4d3a3899/run-receipt.json) |

九套共225份proof（核心仅5份normal proof，另5撤权结果）、454原PNG及96个附件副本；444原图的摘要与proof绑定已核，核心10图原协议没有PNG摘要字段，不伪称已有绑定。2688个实收资产摘要匹配固定dist。元数据核验不等于目视全部图片。

## 视觉与资源收尾

实际目视40张唯一原图：新32全部（root桌面8、A平板8、C手机／工程305各8），另root看八套旧回归各1代表图；不把重复查看或附件计为新图。未见新增横向溢出、金额／日期裁切或错误正文遮挡。完整长列表、多数展开项仍在部分镜头外，前述pending及顶栏范围限制保留，不据文件名推定可见内容。

独立只读核验12:41:39.7811849Z、root12:41:12.3355753Z：[基线](../artifacts/market-passive-details-resource-baseline-20261022.json)与[最终记录](../artifacts/market-passive-details-resource-final-20261022.json)的六日常PID、原生七位UTC启动时间及可执行路径逐字段一致，127.0.0.1:8000／5173／15432归属不变；本轮11个direct测试PID均不存在，4174无监听。未向日常服务发送HTTP／SQL或启停其进程，不将进程身份一致解释为自然运行数据库全指纹静止。

有限七类已完成，不保留无界“其余发现”开态待办。随后[当前0040正常API真实20条边界](acceptance-incident-pagination-service-20261022.md)另以新自有TEST库完成实际联验，不把本轮离线夹具重标为其证据。完整UX-03／T19／T24、自然到期、多日运行、TTM及真实模拟许可仍独立验收。
