# 所选实验摘要契约

2026-10-19，MKT-06当前单品种工程契约；对应范围已[验收](acceptance-market-experiments-20261019.md)，不是全产品或真实模拟许可。复用现有固定比较报告，不改冻结金融源码、原报告或数据库结构。未选择时不读取账户收益，不自动选择最近/最佳实验。

## 只读接口

统一前缀`/api/v1/market-experiments`。请求参数闭合、唯一，全部响应`no-store`。独立schema只读预检通过后，全部业务投影读取使用实际库身份核验及同一RR/READ ONLY事务，不调用锁定式账户/比较读取。fixture即使空目录也须真实TEST库及TEST品种；real不能使用TEST身份。真实模拟许可保持关闭。

### 目录 GET /

参数：`instrument_id`、`scope=real|fixture`，`include_archived=false`、`limit=20`（1–20），可选`context`、`cursor`。仅返回本品种/范围的可见strategy账户，不能选择隐藏基准。返回：

```text
contract: market-experiment-directory/v1
scope, instrument_id, include_archived, checked_at
simulation_enabled: false
items: Choice[]
total_count, context, next_cursor
```

`Choice`字段：`account_id, name, instrument_id, scope, currency, created_at, archived, release_archived, release`。
`release`字段与账户既有FrozenStrategyRelease一致：`id, version, algorithm_id, published_at, config_hash, code_hash`。name来自此原发布，不伪造账户别名。一个明确选择项同时固定发布与账户；不得自动选第一项。目录只验证身份/冻结配置引用，不声称完整重放或健康。完整成员及可见性进入固定分页上下文；后页追加不混用资格变化，源变更409，不只过滤原账户目录的首屏。

### 摘要 GET /{account_id}

必填：`instrument_id, scope, release_id`；可选`include_archived=false, report_id, start_at, end_at`。不传report_id只采用经过当前双方头/估值水位/后续检查核验的current_report_id，不能取最新历史或最后完整报告兜底。start/end必须同时给出、绑定显式report_id且为该报告已有精确端点。

```text
contract: market-experiment-summary/v1
scope, instrument_id, checked_at
account: Choice + initial_cash + binding_hash + revision + state_hash
pair_id: hash | null
current_status: not_configured | waiting | pending | blocked | ready | incomplete
current_report_id: hash | null
report_selection: current | fixed
report: 原account-comparison/v1载荷（可为后端select_range结果） | null
max_drawdown:
  basis: selected_report_points
  strategy: decimal | null
  benchmark: decimal | null
  reasons: 受控code[]
missing_reason: 受控code | null
```

核验可见策略账户、原release、完整冻结事实链/缓存、独立基准配对、双方事实及原报告封存引用。复用`accounts._reconstruct`、`benchmark_service.verify_pair`、`comparison_service.verify_report`；普通SELECT装载行，不调用`accounts._row`或`lock_pair/history/detail`。当前状态与显式固定历史报告独立，历史不可冒充当前。

NAV、收益、费用、币种与区间全部来自这一份report。只读后端额外以Decimal计算所选报告点的最大回撤，完整日点且期初NAV>0才给值；缺点/无报告返回null及原因，不给连续盘中回撤承诺。不得改写原comparison合同或在浏览器重算收益。完整报告验证与区间数学的复用范围须如实验收，不以封存哈希关系冒称全部数值重演。

### 报告目录 GET /{account_id}/reports

必填：`instrument_id, scope, release_id`；可选`include_archived=false, limit=20, context, cursor`。同样重新核账户资格与配对。返回：

```text
contract: market-experiment-reports/v1
scope, instrument_id, account_id, release_id, pair_id, checked_at
items: {report_id, start_at, end_at, known_at, published_at, status}[]
total_count, context, next_cursor
```

无配对时pair_id=null、空列表。列表只提供固定报告引用，数值仍由摘要精确读取。分页固定实际库及完整报告成员，避免跨范围/改变集合混页。报告目录不按收益排名。

## 页面与选择

独立全宽卡片放在走势图之后、资料之前；行情失败/未就绪也可读取独立固定报告。默认“尚未选择”，同页展开选择器，所有页均可达；明确归档开关。没有可见实验时说明当前模拟未开放，创建按钮真实禁用并提供数据门槛只读入口。

核心显示账户名称、原发布版本、开户时间、币种、所选报告区间/截至、完整性与当前状态，以及策略/基准期末NAV、区间收益/收益差、策略区间费用和已保存日点回撤。行情、策略观察、估值三个时间独立。缺项不填零，不混当前现金、其他币种、历史回测或固定MA。

完整配置/报告标识、双方费用/分红、报告历史、范围选择、净值图在原页展开；图与数字共享同一report及精确端点。复用现有ComparisonChart、decimal/return格式器与严格报告解析器。解析器仅把所需账户上下文类型缩窄，不伪造完整AccountDetail填空。

实验选择仅保存引用，不存收益。专用market_experiment_* URL元组/按scope+instrument的偏好不复用simulation_scope/account；返回、刷新、Back与迟到请求均不误选。权限/能力撤回、坏200或选择变更撤下旧主体和数值，引用可以保留并明确不可读取，不回退另一账户。查看注册策略仍用精确release链接并保存返回来源。

URL有“仅scope/instrument、未选择账户”和“完整账户/发布引用”两种有效形态；报告与精确端点依附后者。初始市场入口规范化为前者，Back不会从本机偏好复活后来选中的账户。保留挂载但隐藏的市场组件不能改写策略/模拟页URL。目录与报告后页还核对跨页成员唯一、固定context/total和累计数量，目录维持created_at/id降序；合法单页不足以证明合并安全。

## 验收

覆盖多发布/多账户/跨页/隐藏基准/归档/错模式/坏绑定/无配对或报告、current不等于latest、pending/blocked不兜底、完整/缺点、精确区间与费用/回撤。使用新自有TEST库正常业务链，保留源指纹不变；不启动API监听或Worker、不升级原库。浏览器mock与实际进程内HTTP/PG分别记证据，三视口核心、明细、长指纹截图人工复核。
