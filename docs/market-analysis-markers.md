# 市场列表分析标记

## 独立只读接口

`GET /api/v1/market-analysis-markers` 不接受查询参数。正常配置只返回真实范围的 `XSHG:510300`、`XSHG:600519`，顺序与报价摘要一致；不由演示模式、选中实验或搜索改变范围。它不扩充 `market-summaries/v1`，失败只影响分析标记，不撤掉报价或阻断自选。

`market-analysis-markers/v1` 顶层为 `contract`、`scope`、`checked_at`、`expires_at`、`capacity=200`、`items`；每项为完整七字段品种身份、`registered_release_count` 和 `fixed_ma`。前端逐字段匹配当前目录身份。测试可在自有 TEST 库中显式注入双 TEST 配置核验 fixture 范围；正常 HTTP 没有切换 fixture 或任意 symbol 的入口。

## 注册发布数量

数量是同品种、同范围、有效且未归档的精确发布版本数。同一草稿 v1、v2 各计一项；禁用、暂停、停止仍是登记，不代表在线、数据就绪、研究批准或交易许可。草稿、固定 MA、账户和算法家族不加入该数量。只有成功核验的零才能显示为零。

一个候选查询最多探测 201 项，包含归档；超过 200 明确拒绝，不截断后返回错误总数。缺失首品种或包含配置品种的异常多成员登记也进入验证，不能过滤成空。visibility、instance、version 各批读一次，复用运行总览的静态登记闭合校验；验证所有候选后才排除归档。它不加载运行、心跳、任务或账户证据，也不因当前算法代码变化抹掉历史登记。

## 固定 MA 原观察

`fixed_ma` 有 `state`、可空 `observation`、可空 `quality`。股票为 `not_applicable`；ETF 无记录为 `not_collected`，明确禁止研究或日线展示为 `not_permitted`。只有 `recorded` 才携带原观察及质量。

读取原始最新 Observation，不按类型、状态或时间预滤后选择旧好记录。核对完整封存快照、成员、日历和日线后，在原 cutoff 上调用纯 MA 内核，逐项复算 status、reason、MA5、MA20；不重新生成或写入观察。原 formal、initialization、backfill、revision 及其判断日、生成时点、ID、snapshot、input hash 如实保留。正常样本不足只能是 backfill／revision，不用较旧 formal 补位。

质量依据已知完成日历区分最近完成或历史记录；HTTP 核对新鲜不表示原判断现在有效，回补、修订或初始化不是新的正式信号。固定项不加入注册发布数，也不授予股票 MA 或研究资格。

## 一致性与界面行为

一个 RR／READ ONLY、禁 autoflush 事务先验证实际配置目标及当前结构，再取得共同检查时点。TTL 严格大于零、最多 60 秒，并缩短至已知日历边界；GET 无写入、来源 IO、锁账户或排任务。

坏最新、登记损坏或数据库故障为 `503 MARKET_ANALYSIS_MARKERS_UNAVAILABLE`；容量超限为 `422 MARKET_ANALYSIS_MARKERS_CAPACITY_EXCEEDED`；任意或重复查询参数为 `422 INVALID_MARKET_ANALYSIS_MARKERS_QUERY`。

目录展开共享一次分析批读，筛选不额外下载；隐藏遵循 Activity 的暂停与取消边界。普通 503／容量超限可保留标明“原记录·当前未核对”的旧值，403／坏 DTO 清除本缓存族，后续失败不得复活。发布或归档成功只失效分析缓存，不刷新报价。紧凑标签显示计数和固定 MA 原状态／日期，完整口径及锚点在本页展开。
