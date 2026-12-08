# 独立分红查询存储、只读分页与同页历史验收

## 当前状态

独立查询的0034两表、有限写入、固定双锚分页与同页历史已完成本单元验收：真实PG、DTO跨栈、四宽浏览器，以及一次新真实来源到当前页面均通过。隔离预览已结束，测试API和自建库均已清理；**不是日常服务切换或T24总体验收**。日常0033库和常驻进程未切换，真实模拟及TTM仍关闭。

## 方案与实现

比较扩展资料七来源批次、独立查询快照＋收据两种方式，继续采用后者，取舍见[设计](stock-distribution-query.md)。查询失败不拖累公司/估值资料；不建设缺少稳定事件ID的经济事件修订链，也不按除息日去重。

- 正常迁移`0034_stock_distribution_queries ← 0033_stock_profiles`新增两张独立表及4个不可变触发器，当前结构55表。原资料表、目录权限、金融冻结源码、13项v3扫描不扩展。
- 来源合同不变；新增完整冻结验证，与新收据完成后120秒的准入分开。锁定品种后用实际UTC准入；读取用原真实登记时点重验当时准入，不把历史“刷新”为当前收取。
- 精确已存重试保留原收据；同事实新收据及A→B→A复用原快照，首次快照和独立查询/登记时点分开。新查询及每页收取均严格向前，坏最新拒绝，不回退。
- 唯一GET `/api/v1/instruments/XSHG:600519/stock-distributions?limit=5`使用`stock-distribution-query-read/v1`；游标固定快照、收据、查询范围、页长及位置。校验和不是授权签名。每次RR/只读事务先固定快照再取检查时间，无flush、来源IO或任务创建。
- 前端默认折叠，展开才读已保存查询；保留核心报价及五条资料摘要，不偷偷替换其partial边界。继续读取追加同批记录，重新读取整体换批；同日多条按查询位次保留。时间、原字段及双轮依据同页展开，不新增二级页面。
- 503续页失败保留明确日期的已读记录并标未读完；403/404/409或坏响应撤下该族缓存，迟到结果不能恢复旧数据。资料摘要尚未收取时独立查询仍可读；明确资料撤权同步撤下历史，不借另一入口绕过。

## 已验证证据

| 范围                  | 实际结果                                                                                                                                                                                                                                                                   |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 来源/存储/CLI离线组合 | [244通过](../artifacts/stock-distribution-query-storage-offline-20261020.xml)，无DB、来源或服务操作                                                                                                                                                                        |
| 新两表实际PG          | [8通过](../artifacts/stock-distribution-query-storage-pg-20261020.xml)，新自有库；正常迁移、幂等/并发/回滚、原准入/时间顺序、只读和不可变/非空降级保护                                                                                                                     |
| 实际HTTP/PG           | [最终4通过](../artifacts/stock-distribution-query-http-pg-final-20261020.xml)，新自有库；全库与序列指纹、RR/只读SQL门禁、空态、9条两页、40条8页、新收据/新头不串批、撤权与坏最新；[首次4项DTO捕获](../artifacts/stock-distribution-query-http-pg-20261020.xml)另留，不合计 |
| 读合同及路由离线      | [94通过](../artifacts/stock-distribution-query-read-final-offline-20261020.xml)，含先固定RR快照再赋检查时钟；DB非UTC时点正常化，公共wire仍严格UTC                                                                                                                          |
| 实际DTO跨栈           | [显式1通过](../artifacts/stock-distribution-query-crossstack-optin-20261020.xml)，读取真实PG/HTTP捕获的空态及三组完整分页，独立复算语义、完整收据、页元数据、scope及游标校验和                                                                                             |
| 前端新旧专项          | [79通过](../artifacts/stock-distribution-query-ui-unit-accepted-20261020.xml)，含49解析、11历史交互、18原资料及1跨栈                                                                                                                                                       |
| 预览工具离线          | [46通过](../artifacts/stock-distribution-query-ui-harness-offline-20261020.xml)，诊断落盘失败仍回收子进程；未知提交/退出/引擎清理保留库，不强制断开数据库连接                                                                                                              |
| 独立浏览器/组合回归   | [独立12通过](../artifacts/stock-distribution-query-browser-accepted-20261020.xml)；[组合43通过](../artifacts/stock-distribution-query-browser-combined-20261020.xml)包含这12项及旧语义/锚点/窄屏，不相加；闭合GET夹具，无真实API/DB/来源                                   |
| 最终完整后端          | [9600通过、1326未选中](../artifacts/stock-distribution-query-backend-final-20261020.xml)，64.93秒，两个既有框架弃用提示；包含新增快照时钟及46项预览工具回归，未选中不算通过                                                                                                |
| 最终完整前端          | [默认3857通过、7项opt-in跳过](../artifacts/stock-distribution-query-frontend-default-final-20261020.xml)，32.92秒；包含上述78常规专项，实际DTO跨栈另显式1通过，跳过不算通过                                                                                                |

后端Ruff和567文件格式检查、前端ESLint/Prettier/build及`git diff --check`通过。构建仍有既有主包超过500kB的告警，未用调高阈值隐藏。

收尾发现新的实际DTO跨栈测试无条件依赖被忽略的本机产物，干净检出将缺文件；已按现有惯例改为`LAICAI_STOCK_DISTRIBUTION_QUERY_CROSSSTACK=1`显式开启。不开启不读产物，开启后缺失/坏捕获仍失败，不假绿。此前3858/6的回执保留为拆门禁前阶段结果；最终默认3857/7与独立跨栈1分开记录。

新UI第一轮[14红64绿](../artifacts/stock-distribution-query-ui-unit-20261020.xml)保留：11项是测试库不存在`fireEvent.toggle`辅助方法，改为真实toggle事件；3项揭示资料撤权后仍出现空历史入口，已将撤权边界提升到始终挂载的页面owner并清理历史缓存。不是删除旧断言或把旧值保留为“独立数据”。后续79项通过。

独立审查还修正深层恶意scope导致原生异常、合法多位尾零金额误拒，以及原快照/当前收据的微秒和日期关系；解析坏响应统一`INVALID_RESPONSE`，不降级成保留旧页的普通网络失败。前端生产不新增运行时密码哈希验签，Node跨栈复算与浏览器结构/时间验证明确分开。

浏览器首轮8绿4红来自两轮相同URL匹配两元素的测试定位器，收窄到第一轮第一页后12绿，原失败回执保留。实际可用宽1425/1009/375/305，逐项测可见子节点、按钮文字及图标几何，无横溢/重叠；305为工程补充，不冒充真实320经典滚动条。四宽8张[核心/展开截图](../artifacts/stock-distribution-query-browser-accepted-20261020/)已逐张查看；长区域展开图是布局QA，不作为真实来源截图。

## 本轮新真实来源到页面

仅运行一次测试专用`accept_stock_distribution_query_ui.py --serve`，正常调用`collect_and_publish`，不是实跑CLI参数层；源子进程使用既有40/45秒预算，无旧捕获回填、七来源采集或Worker。新自有`laicai_test_process_2b3c89de015e40a39952a084383ecbfb`（OID762086）正常迁移至0034/55表，只有新查询两表在准备阶段变化。

- 新查询2026-10-20 **13:52:27.823295Z—13:52:28.322942Z**，两轮各2页、9条；实际登记**13:52:28.355162Z**。原始页5670/4614字节；完整行、哈希、来源时点保存在[source.json](../artifacts/stock-distribution-query-ui-20261020T135224Z-b98240a18ef14d4daec964f8d8e82269/source.json)。页面时区为北京时间。
- 测试专用只读入口8042使用正常当前应用路由/构建页面，五个自动采集/监测开关关闭，DBAPI连接默认只读且SQL门禁拒绝写入，HTTP仅GET/HEAD。自动HTTP完整分页与新来源逐条相等，资料摘要诚实返回未收取；不向空库补假报价。
- 实际IAB当前页面先读5/9，点击继续后9/9并显示“本次固定查询已列全”；第一条2026-06-26、`28.02423`元/股，最后一条2022-06-30、`21.675`元/股。原字段与双轮依据同页展开，来源URL/哈希/字节数和固定双锚点可见。[人工记录](../artifacts/stock-distribution-query-ui-20261020T135224Z-b98240a18ef14d4daec964f8d8e82269/browser-review.json)与自动分页检查范围分开。
- 关闭临时标签后以该轮STOP标记结束；持有API子进程1716退出，浏览器期间全库/序列指纹不变。[最终回执](../artifacts/stock-distribution-query-ui-20261020T135224Z-b98240a18ef14d4daec964f8d8e82269/receipt.json)为`accepted_and_owned_resources_cleaned`。另以维护库只读核对数据库名/OID均不存在、8042无监听、1716不存在；[独立清理核对](../artifacts/stock-distribution-query-ui-20261020T135224Z-b98240a18ef14d4daec964f8d8e82269/independent-cleanup-check.txt)同时确认日常库OID/0033、股票事实及收据SHA、核查计划、Worker独占连接和原API/Worker进程创建时刻保持。

![真实来源的同页历史，已读9条且不补造报价](assets/stock-distribution-query-live-20261020.png)

实际桌面截图1265×712，比例保持；[双轮证据截图](assets/stock-distribution-query-live-proof-20261020.png)另存。四宽自动布局使用离线受控压力数据，不能冒充这次真实桌面访问或更多真实品种。

## 运行与未完成边界

有限CLI需显式`--once`及默认关闭的`LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED=1`，不会加入Worker扫描。正常函数`collect_and_publish`在来源子进程结束后才开发布事务，未知提交只报未确认，不伪称回滚。GET及普通测试从不采集。

当前代码只支持0034；日常`laicai_local_20261020`仍是0033/OID648138，原API24964/33728、研究Worker42224/40576与5173保持。不为新测试升级该库，不重新装载新结构代码到旧结构；此前日常Worker重载策略阻断仍保留，测试预览不能替代日常切换。

本单元只勾同页独立查询历史；T24总项、经济历史覆盖、实施/支付、TTM、真实金融来源、自动刷新/到期及多日稳定均未完成。隔离库已删除，不留下可误当日常入口的8042服务；本次9条只证明这一固定查询的枚举，不提升官方行动覆盖或账户入账权限。
