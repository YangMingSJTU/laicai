# 精确注册观察的预测输入只读预检

## 选择与范围

比较两条可行路线后，选择A：

| 路线 | 可行性/效率 | 当前架构与约束 | 风险与取舍 |
| --- | --- | --- | --- |
| A 所选发布的精确观察预检 | 已有封存验证器，中等改动 | 独立只读GET与同页组件，不改金融/发行核心 | 增加实际可用的缺项解释；必须防旧formal兜底与缓存假就绪 |
| B 先抽共享封存装载器 | 可行、较快 | 复用T15库存逻辑，无来源授权变化 | 主要是重构，当前用户收益较弱；后续需要时再抽 |

本单元补足T22页面只有静态首个阻断原因的问题，不开放发行、导出、账户或资金入账。允许严格隔离的TEST工程读取，但必须醒目标注，不能提升真实权限。生产金融清单、预测发行/核算、来源批准、依赖与0033结构不变。

## API与选择

`GET /api/v1/predictions/releases/{release_id}/input-preview?strategy_observation_id=<64hex>`。

ID必填，不接受客户端时间、价格、许可或自动latest/formal选择参数。新路由在单个RR/READ ONLY事务中先读精确发布与当前head（只按release，按decision_date/sequence降序，不筛kind/status/revision或未来记录），要求显式ID正是head。不存在/跨发布404，选择变化409 `INPUT_SELECTION_CHANGED`；未来/损坏head不得被旧好记录掩盖。

前端点击“核对当前封存输入”时先fresh GET现有runtime，取其精确`latest_observation.id`；无记录原地显示未记录，不伪造ID或发预检。409最多重新取得runtime并以新显式ID核对一次，仍变化则停止。切发布、目标、来源拒绝、请求失败或过期必须撤下旧预检，不显示假就绪；无目标也能核对已有事实。默认不自动请求，不影响已有预测统计/历史上下文。

## v1响应合同

固定字段（无原始行情、方向输出或完整许可注册表）：

```text
contract: prediction-input-preview/v1
release_id, strategy_observation_id, instrument_id
config_hash, code_hash, data_mode: real|fixture
checked_at, expires_at                 # 实际UTC读时点，最长60秒；不改原收取时间
status: blocked|not_checked            # 永不返回ready
reason_code: PREVIEW_BLOCKED|ISSUANCE_TRANSACTION_NOT_RUN
snapshot_id, source_observation_id, calendar_snapshot_id
instance_revision: positive-int|null
observation_instance_revision: positive-int
input_context_hash: 64hex
observation: {kind,status,decision_date,generated_at,recorded_at,valid_until}
market: {record_status,sample_count,coverage_start,coverage_end,received_at}
calendar: {record_status,calendar_id,evidence_hash,coverage_start,coverage_end,session_count,as_of}
target: {status,horizon_sessions,start_date,end_date,start_close_at,end_close_at}
checks: 固定顺序7项
limitations: string[]
```

`record_status=verified|invalid|not_checked`。market只在完整封存验证后输出样本数、区间与实际最大received_at；否则这些值为null，不用0。calendar的as_of不是收取时间。target `status=resolved|unavailable`，仅解目标日期，不计算预测；缺目标时全部null，已有目标但覆盖不足保留其horizon_sessions，日期全null。

checks顺序：`target,sealed_input,registered_observation,calendar_target,formal_window,prediction_use,strategy_intent`。每项只含`category,status=verified|blocked|not_checked,reason_code`；verified的reason为null，其余为固定白名单代码。任何blocked使顶层blocked；没有阻断也仍not_checked/ISSUANCE_TRANSACTION_NOT_RUN。TEST用途项为not_checked/FIXTURE_PREVIEW_ONLY，绝非真实批准。

## 核验与失败边界

- 读取所选观察自己的行情快照、原固定MA封存、日历与完整位置成员；复用`input_contract.validate_calendar_seal/validate_snapshot_seal`、`service.formal_fact_inputs`。不查行情页另一快照。
- 发布配置/代码/实例、观察id/input_refs/input_hash、原run/attempt/请求与时序均精确核对；必要时用原generated_at对不可变观察做纯重演校验，不生成新记录、调用发行或返回新方向。
- 初始化、insufficient、旧实例revision、过期观察分别阻断，不寻找旧formal/valid。当前时窗沿用原delay/deadline；到期只计封存交易日，不猜工作日。
- 每条实际来源用source_id/evidence_hash检查独立预测用途，不用“注册表非空”、普通行情或T14历史假设代替。
- 数据/规则缺项使用闭合原因；数据库故障为静态503，未知异常不回传异常文本或连接参数。缺许可不阻止其他事实项诊断，不停止在首个原因。
- read_only副作用断言必须覆盖INSERT/UPDATE/DELETE、行锁、入队、来源IO及时间/批准修改。请求只读检查，非“通过后可发行”令牌。

## 验收清单

- [x] 正常封存、初始化、样本不足、无目标、错发布/旧head、过期/跨窗、日历不足、坏新成员、原发布证明不符、用途撤回、实例变化及TEST隔离；离线与实际PG覆盖分开记录。
- [x] 新自有0033 PG与实际进程内HTTP确认RR/RO、查询无行锁、写入/队列/全库指纹不变；不启动Worker，不动日常库。
- [x] 严格前端合同、取消/晚到/选择变化有限重取、读取失败及TTL过期撤旧结果；请求全GET。
- [x] 1440/1024/390及305工程宽度同页展开核验，保持现有主题，不把工程夹具当真实预检；核心统计优先于核对卡片。
- [x] 仅按实际结果[验收记录](acceptance-prediction-input-preview-20261020.md)，不勾T22正式发行或全计划。
