# 决策窗口来源生命周期实施方案

状态：0039有限单元已通过[独立验收](acceptance-decision-source-lifecycle-20261021.md)。以下为原取舍与边界，不代表当前头持续Worker或完整T19通过。

## 目标与边界

0038比较有限单元验收后，继续完整T19中的决策窗口来源。保留每个原window／resume epoch／机会的实际转换，不因后续新窗口或知悉清除旧错过。当前提醒的截止派生提示继续存在，但不是已持久化missed。日常0033及真实模拟许可不变。

## 方案取舍

| 方案 | 可行性与效率 | 约束与架构 | 风险及适用条件 |
| --- | --- | --- | --- |
| 0039行级事务捕获＋提交后不可变证明 | 复用逐来源投递，覆盖所有已flush窗口变化 | 单版本单体；不改变冻结金融写者，推荐 | 必须处理resume事实先于账户头、命令晚于窗口写入的中间状态；捕获失败会回滚原事务 |
| 在resume／submit／诊断／advance各分支显式追加事件 | 可直接携带最终上下文，调用关系更直观 | 需修改冻结金融写者并重新封存所有入口 | 分支遗漏及多次flush语义偏离风险更高；适合整体重构金融命令生命周期时采用 |

选择第一项。正常锁序保持command key→account→window；capture只普通SELECT和追加journal，不取平台锁或反向业务锁。源码未变不代表迁移无风险，必须验证正常resume及最终截止回滚。

## 捕获与证据

独立`platform-decision-source/v1`、0039安装marker及delivery/v6，来源键是window的64位摘要，不是账户UUID；其他家族约束及旧事件字节不动。原七项可变列保存OLD／NEW，稳定上下文保存账户／发布／epoch、原日历承诺、窗口五时点、创建时点及品种身份。未知原因闭合为固定代码，不复制诊断原文。

动态P指SQL时已登记的同账户事实前缀，不能冒称最终账户头。正常resume先flush事实及窗口，后推进账户头；只允许精确该resume事实比row head多一条且previous_hash匹配的中间态。其他场景要求头一致。capture不要求当前command已插入：原_command在action返回后才插命令，consumer只能在事务提交后固定P验证完整命令链。

no_trade捕获精确不可变receipt的ID／全局sequence／原R／末fact／状态hash／消费时点，避免后续读取时借未来收据；不复制原研究、readiness或金额。submitted使用P内的原submit事实、window／epoch／order provenance及精确命令。旧消费修复可复用原事实／收据，不宣称新建或新增金融修订。

原窗口绑定、固定P和金融消费分开证明。no_trade复用原完整收据验证且verify_command=True，额外严格核JSON类型与完整响应；submitted核原请求／命令及不可变来源。blocked／missed可能由回滚后的独立诊断事务写入，没有成功submit command，不能虚构。missed／superseded只能据捕获记录和原绑定陈述状态；REGISTERED_VALIDITY_EXPIRED可早于原截止，SIGNAL_BEFORE_RESUME_BOUNDARY缺当时所选快照锚，不冒称完整因果重演。

## 状态与展示

普通等待不造故障；原受阻后同窗口的已核验提交／no_trade才可结束相应关注，不等于成交、现金变化或交易许可。missed保留历史错过标记；新window／新epoch是另一个主体，不能替旧窗口恢复。superseded可发生在窗口开始之前，不套用交易终态的起点限制。

NEXT_COVERAGE_MISSING是终态后独立后继缺口，不改变原消费结果；advance可在同一last_checked_at再更新它，允许合法同时间连续来源，不能编造独立发现时点。当前只读alerts／attention继续派生overdue，持久sampler及absence退出该家族，HTTP不写历史或联网。

核心转换、原故障／错过、决策收盘／窗口起止、核验口径常显；完整原身份、OLD／NEW、来源／平台时点及不透明证据同页展开，不新建二级页面或暴露原金融消费payload。

## 验收与剩余计划

先私有／公开合同、固定证据纯测，再新自有TEST库正常写者：resume中间头、缺输入／故障、submitted／no_trade、消费复用、早于截止missed、截止前superseded、旧错过与新窗口独立、同时间后继缺口，以及最后时限触发整事务回滚。另验原子receipt／响应丢失／双消费者／迟小号、不可变保护、公开隐私、只读GET和实际limit20 DTO。

前端严格跨栈与四宽离线浏览器分别验收，跳过不计通过。当前头持续Worker的新journal／delivery及序列差量oracle、真实20边界、冷网络、多日稳定、日常新代码装载及完整T19仍待验。不把计划或结构计数当执行证据。
