# 订单确认来源生命周期

本合同记录合成账户的订单确认任务如何进入平台告警。它不新增成交、公司行动或资金写入权限，也不把任务恢复等同于订单全部成交。实现分为来源捕获、原子投递与只读成功证明三层。

## 1. 独立捕获边界

正常迁移 `0035_confirmation_source_events` 继承 `0034`，为 `confirmation_runs`、`confirmation_attempts` 安装 SQL 行触发器，并新增独立标记 `platform_confirmation_source_capture`。只记录安装后的实际 INSERT/UPDATE（插入/更新）；不回填已有任务，不把 Python 中间赋值补成历史事件。业务行与来源事件在同一事务提交或回滚；无变化的投影不新增事件。

共享日志 `platform_task_source_events` 保留旧研究、回测的 `platform-task-source/v1`；确认来源使用 `platform-confirmation-source/v1`。两类关系、上下文与校验器闭合分派，不扩宽旧合同。出现新确认历史后，降级必须拒绝，不能删除或重标历史。

## 2. 私有身份与时间

私有上下文固定 11 项：`account_id`、`visible_account_id`、`account_role`、`binding_hash`、`pair_id`、`instrument_id`、`currency`、`data_mode`、`submit_fact_id`、`order_id`、`due_at`。

仅允许独立 TEST 数据库中的 fixture（合成验收）身份。策略账户映射到自己；隐藏基准账户通过不可变配对映射到可见策略所有者。原 submit fact（提交事实）、订单与原开盘对应的确认期限必须一致。运行和尝试各保留自己的 OLD/NEW（变更前/后）字段及可空证据哈希，不捕获 lease token（租约令牌）。

`captured_at` 是数据库捕获时间，不是提交时间或业务处理时间。SQL 校验内部时序与原期限，不因合成测试的未来业务时钟阻断金融写者；DTO（数据传输对象）和消费者仍拒绝发生时间晚于捕获或核查时间的证据，不能据此投递成功结论。

## 3. 逐来源原子投递

确认回执使用 `platform-task-delivery/v2`，仅接受确认来源；旧回执 v1 仍仅接受旧来源。每个 source ID（来源编号）只有一条不可变回执：健康基线可记为 `ignored`；需要平台记录时，告警事件与 `observed` 回执在同一次消费事务内原子提交。

编号是分配顺序，不是已提交前缀。消费者查询未投递行、逐条验证已有回执及同一任务的行边，不使用 MAX（最大编号）水位或重新读取可变任务来补历史。先取得平台事务级 advisory lock（咨询锁），再追加平台记录；捕获触发器不抢该锁，消费者不反向锁业务任务行，避免与金融写者形成锁序环。

## 4. 写前公有投影与 ACK

写告警前生成 `platform-confirmation-projection/v1`，存入 `platform-confirmation-transition/v1` 的 `confirmation_transition.source_projection`。公开可见所有者和账户角色，不公开隐藏基准账户、submit ID、原证据哈希、配对或绑定原文。私有来源摘要是服务器引用，不能由浏览器投影反算。

ACK（确认已阅）沿用不可变公有快照，不重新查询私有资料或改写旧事件；它不证明恢复，也不授予交易权限。

## 5. 等待、故障与迟到事件

缺少开盘或公司行动证据是等待，不自动制造故障。真实失败、租约过期等保留原来源与时间；未知原因只归一为受控代码。旧采样故障交接必须保留原事件、原因、尝试及发生时间；原信息级等待不能被补成历史故障。

迟到的旧尝试不得借用较新成功对，也不得把新一代重新显示为等待；归为 `source_unverified`（来源未核验），保留已有故障锚点。较早的新故障不能替换较晚的既有故障。

## 6. 成功证明不是成交承诺

成功必须配对同一代 run/attempt（运行/尝试）、证据 ID 与完成时间，并核对精确 `confirm:<run_id>:<attempt>` 命令、请求摘要、响应版本和状态哈希。证明器只读不可变事实前缀与收据，重新执行纯重放；固定前缀全部事实的登记时点必须不晚于两边成功捕获及核查时间，不能把登记时间称为提交时间或强制晚于业务处理。不调用账户写者、源适配器或刷新入口。缺失、冲突或时序不合法时撤下可信财务锚点，显示未核验。

新 confirm fact（确认事实）可能合法产生零成交；订单早已终态时，也可能只有本次确认命令而无新 fact。两种结果必须分别证明，不能由 `succeeded` 字段推断资金释放。只有存在真实旧故障且后续证明成立才称恢复；无故障的信息等待结束不冒称故障恢复。

## 7. 验收边界

本页描述技术合同。真实 PostgreSQL 正常写者、进程内HTTP只读展示及实际公开 DTO（传输对象）跨栈的有限验收已通过，见[记录](acceptance-confirmation-source-lifecycle-20261021.md)；不据此声称冷API网络、0035持续Worker、真实20条边界跨页或完整T19通过。入口见[私有合同](../backend/src/laicai/platform/confirmation_source_contract.py)、[投递适配器](../backend/src/laicai/platform/confirmation_source_delivery.py)与[成功证明器](../backend/src/laicai/platform/confirmation_source_results.py)。
