# MKT-05：市场主策略显式选择

市场主卡可在固定 MA5/MA20 与**明确选中的注册策略发布**之间切换。发布目录不按收益排名，也不自动挑选最新发布；无记录、读取失败和选择失效均不补示例、中性或零仓位。固定 MA、注册观察与所选账户实验是三条独立读取链。

## 三个只读接口

公共前缀为 `/api/v1/market-strategies`，仅注册 GET。

| 路径 | 用途 | 额外查询参数 |
| --- | --- | --- |
| `/market-strategies` | 当前品种的注册发布目录 | `limit`、`context`、`cursor` |
| `/market-strategies/{release_id}` | 精确发布与最近观察、运行证据 | 无 |
| `/market-strategies/{release_id}/observations` | 该发布的固定上下文历史 | `limit`、`context`、`cursor` |

上表路径相对 `/api/v1`。每个接口都要求 `instrument_id`、`scope=real|fixture`；`include_archived=true|false` 可选，默认 `false`。参数名、重复参数和取值均闭合校验。`release_id` 必须是规范小写 UUID，不支持 `latest`、`best` 等别名。

品种格式为 `[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}`。`fixture` 仅接受已登记的规范 `TEST:` 身份，实际连接库名还必须包含独立的 `test` 下划线分段；`real` 拒绝 `TEST:`。不存在的品种不会临时创建。

分页 `limit` 为 `1..20`，默认 `20`，不接受前导零。`context`、`cursor` 是不透明 URL-safe 令牌（`[A-Za-z0-9_-]`，最长 2048 字符）；`cursor` 不能脱离 `context` 使用。后续页必须保持品种、范围、归档开关和页大小。没有 `as_of` 查询参数，读取时点由服务生成。

## 闭合响应合同

所有成功响应共有且仅有以下公共字段：

```text
contract = "market-strategies/v1"
scope, instrument_id, include_archived, as_of
```

时间使用 UTC ISO 字符串，至多六位小数秒；权重、指标值保持十进制字符串，缺失使用 `null`。前端对响应及嵌套对象闭合校验，不接受额外字段。

| 响应 | 公共字段之外的字段 |
| --- | --- |
| 目录 | `context, total_count, items: Choice[], next_cursor` |
| 摘要 | `release: Release, runtime: ObservationRuntime, instrument_research_enabled` |
| 历史 | `release_id, strategy_version_id, config_hash, code_hash, context, total_count, items: StrategyObservation[], next_cursor` |

`Choice` 仅含 `release_id, draft_id, name, version, strategy_version_id, algorithm_id, config_hash, code_hash, published_at, archived`；排序为 `published_at DESC, release_id DESC`。目录读取所有符合条件的发布再分页，不调用逐项运行检查，不把第一页视为全部候选。

摘要复用既有完整形状：

- `Release`：`id, draft_id, draft_revision, version, strategy_version_id, config, code_hash, config_hash, published_at, instance, archived, lifecycle`。配置保留发布原值，`prediction_target` 可缺省。
- `ObservationRuntime`：身份字段 `release_id, instrument_id, strategy_version_id, algorithm_id, config_hash, code_hash, data_mode`，以及 `checked_at, instance, worker_status, worker_last_scan, registered, last_run, next_window, next_retry_at, latest_observation`。
- `instance`：`release_id, revision, desired_state, actual_state, reason_code, reason, updated_at`；`lifecycle`：`release_id, revision, archived, updated_at`。
- `last_run` 可为 `null`，否则含 `id, status, decision_date, kind, attempt, updated_at, reason_code`；`next_window` 可为 `null`，否则含 `decision_date, window_start, window_end`。

`runtime.checked_at` 与摘要 `as_of` 是同一个检查时点，`release.instance` 与 `runtime.instance` 一致；不调用另采一次时间的通用发布序列化器。

观察复用 `StrategyObservation`：身份字段与上文相同，另含 `id, kind, status, direction, target_weight, cash_weight, reason_code, decision_date, generated_at, recorded_at, valid_until, explanation, metrics, limitations, inputs, run_id, attempt, instance_revision, contract_hash`。`metrics` 项仅含 `key, label, value, unit`；`inputs` 仅含 `snapshot_id, input_hash, source_observation_id, calendar_snapshot_id, calendar_id, calendar_evidence_hash, cutoff, sample_count, sources`，来源项仅含 `source_id, evidence_hash, evidence_refs`，不返回原始日线载荷。

## 一致性与失效处理

结构健康预检在业务事务之前执行。业务读取在单个 `REPEATABLE READ`、`READ ONLY` 事务中完成，关闭自动 flush，仅普通 SELECT，不拿发布行锁、业务锁或平台锁。实际数据库名必须匹配配置；分页指纹绑定数据库 OID 及配置的主机、端口和库名，不据此宣称已核验实际服务器或数据库角色。

目录上下文固定完整候选成员的指纹、数量、身份、页大小和首次 `as_of`。新增发布或归档导致候选变化时返回 `409 MARKET_STRATEGY_CONTEXT_CHANGED`，不能继续混页；前端撤下旧目录选项，要求独立刷新。

历史按 `sequence DESC` 读取，但不公开 sequence。首次上下文固定 `recorded_at <= as_of` 的成员、水位和完整投影指纹；后续只读该时点及水位以内的事实。新高号不混入旧页，空历史也保持原空 cohort；若晚提交低号改变旧 cohort，成员指纹不符即 409，不能只相信最大序号。页面可保留标有原读取日期的已读前缀，但停止续拼，须显式重新读取历史。

未知参数、坏令牌及跨身份上下文为 422；无精确发布为 404；归档未显式允许为 403；发布与请求品种不符为 409；存储或观察核验失败为静态 503。成功和受控失败均 `Cache-Control: no-store`，不暴露 SQL、连接信息或原始异常。

## 最近记录不等于当前有效

摘要先按精确 `release_id` 与当前读取时点选取原始最新候选（交易日、sequence 降序），再核对范围、版本、配置与实现指纹，并要求它与运行摘要中的最近观察一致。历史也先取原候选，再逐条核对；不能预过滤坏绑定后借用更旧的好记录。

`valid` 必须满足声明样本数不低于**该精确发布**的 `config.minimum_history`；这是读取语义核验，不重新计算策略。非偏多方向目标权重必须为零；`insufficient` 仍允许较少样本，但方向、两项权重为 `null`、指标为空。最新不足、过期或旧调度修订都不向前寻找另一个 valid 兜底。

只有正式、valid、当前调度修订、未到有效期、研究能力开放，并且当前运行意图、实际运行状态、任务登记和新鲜专用心跳均成立时，主卡才标“当前有效观察”。页面检查证据最多保鲜三分钟，并按单调经过时间、服务时点及本机时钟保守判断。初始化始终标参考，暂停、停止、过期、旧修订及只看行情状态均不冒充当前信号。

quote-only 沿用注册观察的历史语义：摘要返回 `instrument_research_enabled=false`，既有记录可经显式操作只读查看，不授予研究或交易能力。当前加载代码与旧发布实现不同，可读封存历史，但运行状态保守阻断；不替换旧算法。

## 独立性与验证

策略引用使用 `market_observation_*`，与账户、固定报告及区间的 `market_experiment_*` 分离。浏览器只保存范围、品种、固定/精确发布及归档引用，不保存财务数据；选择变化不改账户、收益报告或金融修订。模块不新增迁移、Worker、后台任务，也不发布策略、启用调度、重演金融或创建订单。

仓库根目录运行本模块纯单元与进程内 API 测试：

```powershell
uv run --project backend pytest backend/tests/test_market_strategies.py backend/tests/test_market_strategy_routes.py
npm --prefix frontend test -- src/market/market-strategy-api.test.ts src/market/MarketStrategy.test.tsx src/market/market-strategy-selection.test.ts
```

这些命令不等于真实行情、实际 PostgreSQL 或浏览器现场验收，也不证明日常服务已运行、保留数据库已升级。实际结果见[有限工程验收](acceptance-market-strategy-selection-20261019.md)。
