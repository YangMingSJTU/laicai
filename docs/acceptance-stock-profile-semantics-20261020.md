# 股票分红状态语义纠偏验收

## 结论与范围

2026-10-20，资料合同、存储准入、当前只读API与同页展示已完成纠偏；日常API已装载，原事实、ID、收据和时点保持。**常驻Worker的新写者装载仍受执行策略阻碍；本次v2真实完整采集失败，未取得新批次。** 因此不宣称整条自动采集已切换成功，也不勾选T24总项。

官方主板A股查询不是实施状态筛选，已过除息日也不能证明支付或个人到账。采用[原事实保留、当前保守投影](stock-profile-status-semantics.md)，而非修改封存历史或等待所有来源重取后才恢复展示。一个当前HTTP协议，不提供旧API或双版本服务。

## 实施内容

- 当前采集与写入仅接受`stock-profile/v2`，七来源解析版本统一v2；每条为`reported`，实施、支付均为`unverified`。同日多条不去重、不虚构排序身份；未知日期、税后值与单位保持。
- HTTP唯一`stock-profile-read/v2`，展示`stock-profile-projection/v1`并明确原`source_contract`。旧v1只经冻结验证器核验原事实；私下反构原payload校验原指纹，不对外嵌套旧`implemented`断言。混版、坏最新或缺原收据拒绝，不回退。
- 当前写者拒绝旧v1，包括精确重试；v2使用新语义及收据摘要域。无迁移，结构仍0033。
- 目录、自选等出口仅投影已知自动提示，不改ORM、能力、原因码或自定义原因。GET保持RR/只读、禁止自动flush，不联网、不排采集。
- 核心区继续展示有日期的报价、PE/PB和所列最近税前每股分红；导航及明细改为“分红记录”，实施/支付未知显眼展示，税务与覆盖向下同页展开。五条仍是首页partial，不冒充完整历史或TTM。

## 实际验证

| 检查 | 结果与证据 |
| --- | --- |
| 完整非integration后端 | [9359通过、1314未选中](../artifacts/stock-profile-semantics-backend-all-20261020.xml)；保留两个既有框架弃用提示。随后增加的4项来源诊断测试不在此轮全量中 |
| 源合同、传输与刷新 | [452通过](../artifacts/stock-profile-v2-source-unit-20261020.xml)；后续[125项复审](../artifacts/stock-profile-v2-semantics-review-20261020.xml)含4项新诊断测试 |
| 原历史与当前读取末审 | [174通过](../artifacts/stock-profile-status-final-audit-20261020.xml)，冻结v1验证器字节SHA保持 |
| 新语义真实PG/HTTP | [5通过](../artifacts/stock-profile-semantics-http-pg-20261020.xml)，各用新自有0033库；RR/只读及全库指纹覆盖空态、v1历史、v2新写入、重试/A-B-A、坏最新与公共提示 |
| 既有存储/HTTP/刷新真实PG | [52通过](../artifacts/stock-profile-semantics-pg-regression-20261020.xml)，自有隔离库，不访问日常库或来源 |
| 完整前端 | [3797通过、6项opt-in跳过](../artifacts/stock-profile-semantics-frontend-all-20261020.xml)；lint、格式及构建通过，保留bundle大小提示 |
| 实际DTO跨栈 | [1通过](../artifacts/stock-profile-semantics-crossstack-20261020.xml)，独立反构v1/v2并复算事实、来源及收据摘要；不声称浏览器新增运行时SHA验证 |
| 最终浏览器组合 | [31通过](../artifacts/stock-profile-semantics-browser-accepted-20261020.xml)：新语义12、原锚点4、窄屏15；封闭GET夹具，不访问API、来源或数据库 |

随后完成T18A测试诊断及字段长度修复后，最新[全后端非integration9376通过、1314未选中](../artifacts/current-worker-confirmation-final-backend-20261020.xml)，已包含表中9359及后增17项测试；不相加计算。此前9359回执仍保留原阶段范围。

第一轮浏览器为[23绿8红](../artifacts/stock-profile-semantics-browser-20261020.xml)：测试将实际`28.02423元 · 税前`误定位为独立`28.02423`文本。检查DOM后只修定位器为完整金额与单位的严格匹配，产品数据未改，原红回执保留。

离线截图含v1/v2各1440/1024/390/305的核心及展开，共16张，已逐张查看。305是带稳定滚动槽的工程边界，不称真实320设备；旧窄屏组合另含320布局。截图中的工程夹具标记不是产品文案。示例：[v1桌面核心](assets/stock-profile-semantics-fixture-v1-reported-core-1440.png)、[v2同日多条](assets/stock-profile-semantics-fixture-v2-reported-expanded-1440.png)、[v2窄屏](assets/stock-profile-semantics-fixture-v2-reported-expanded-390.png)、[305边界](assets/stock-profile-semantics-fixture-v2-reported-core-305.png)。

## 日常装载与保留证据

20:46:54通过既有入口重载API：实际PID24964、启动器33728；静态目录与原五项开关保持，`/api/v1/ready`正常，5173及8000静态页均200。原API40328/18836已退出。停止脚本已成功，但外层误用`$LASTEXITCODE`检查PowerShell脚本而中断；重新核实无监听后正常启动，未把包装检查错误说成停止失败。

唯一日常研究Worker仍为42224/40576，创建于17:41:14。本轮重载命令被工具策略在执行前阻止，之后只读核对其身份保持，**没有改用等价绕行操作**。新API投影正常不能证明该旧进程已装载新写者；也不能从旧PID推定下一次采集的具体结果。13项扫描当前匹配配置，仅证明检查返回，不证明新来源已成功。

三次RR/只读核对（12:38:01Z、12:49:26Z、12:57:11Z）一致，详见[脱敏运行回执](../artifacts/stock-profile-semantics-runtime-20261020.json)和[只读SQL](../artifacts/stock-profile-semantics-daily-readonly.sql)：

- 日常库仍`laicai_local_20261020`、OID648138、0033；190条日线，发布/预测/账户/金融事实/指令均0，队列1项成功。
- 股票快照/收据各1条，全行SHA分别`932ea6fc1c1e515cccad7b351b8913048203ef52fd5cf6fedff15e09a02b0ee2`、`057a5e633e1e2d34d37dbb0193d27828f943b417bee88e2b3fee691b60c1979b`。
- 原快照`3cdd9d147e06e5331c0543d9b5726f9af6d0d68e5d1857c46c74c941000ddae2`和收据`aac4039a8aedc322938182549027cc75816106c2b54facfbc82848773461ca77`保持，原收取09:41:24.737233Z，不随展示纠偏变新。
- 原完成09:41:24.829754Z、下一计划21:41:24.829754Z保持；未强制到期、重标旧数据或开放真实模拟。

真实浏览器实际1265×711，非1440截屏；核心与同页展开均已检查并保存：

![真实页面核心信息](assets/stock-profile-semantics-live-desktop-20261020.png)

[真实同页展开](assets/stock-profile-semantics-live-expanded-20261020.png)。这两张不是离线夹具，也不扩大为其他视口的真实数据验收。

## 失败与下一单元

新v2完整源只实际尝试一次：[1项失败](../artifacts/stock-profile-v2-source-live-20261020.xml)，子进程非零退出，静态`STOCK_PROFILE_SOURCE_UNAVAILABLE`；无完整batch、无发布/写库。该次未保存具体stage/kind，不能事后补写或归因远端。后续只补未来安全诊断并验证隔离import正常，没有重复外查追求绿灯；import通过不解释来源失败。

下一步仍需正常装载当前Worker并验证v2完整实采；再推进[独立查询快照、收据及同页历史](stock-distribution-query.md)。完整经济历史、支付、公司行动覆盖、TTM、真实金融许可、自然到期、跨日稳定和全计划均未验收。
