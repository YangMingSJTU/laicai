# 金融来源工程待审资料包：有限验收

**正常真实来源至私有候选文件的有限链已通过。** 原29362→6d68eb退出0，[原结果](../.local/test-real-finance-packet-8ec1bcd3949d418f9b73076d9f962c51/result.json)为`finite_real_candidate_chain_verified`。本轮只证明候选整理／读取／落盘，没有完成T15、financial ready、金融批准或真实模拟启用。用法及缺项见[模块说明](real-finance-review-packet.md)。

## 正常来源、恢复与固定选择

标准venv正常backup CLI从日常真实库创建独立归档，再用正常restore CLI恢复到新自有PG15432。原logical的`test_scope=false`保持，产品目标仍为`laicai_restored_<restore_id>`及其原marker，没有TEST seed、data_mode重标或数据补造。源／目标恰好均为OID16384，但库名、marker和集群system ID不同；六项身份整体核对，不能套用同集群的OID必不同条件。

只在恢复副本中调用一次原view并保存[选择意图](../.local/test-real-finance-packet-8ec1bcd3949d418f9b73076d9f962c51/selection-intent.json)，随后两次正常packet CLI都使用同一显式snapshot／context。原watermark为1，发布类型`initialization`、状态`neutral`；不是新发行的formal信号。原193行范围为**2026-01-05至2026-10-23**，成交量单位保留`share`。所有原成员、日期、策略／代码及来源时钟留在私有包内，本文不复制逐行价格。

## 原时钟与候选原件

| 末行／原选择字段 | 保留值（UTC） |
| --- | --- |
| 日历`session_close_at` | 2026-10-23 07:00:00（北京时间15:00） |
| `source_completed_at`来源规则完成 | 2026-10-23 09:30:00（北京时间17:30） |
| 原`received_at`及候选`available_at` | 2026-10-25 07:00:13.525221 |
| 原snapshot cutoff | 2026-10-25 07:00:13.525221 |
| 原发布`observed_at` | 2026-10-25 07:00:13.534906 |

这些字段来自原封存日历及行收据，不是实际开盘／成交证明。历史行也保留10-25才接收的原时钟，不能把它们平移为各交易日当时已知。A组实际读取发生在10-25 18:42:08.247224～18:42:08.480720，写入／核验时钟另列receipt；两次导出没有刷新原来源时钟。

两组[私有候选A](../.local/test-real-finance-packet-8ec1bcd3949d418f9b73076d9f962c51/review-a/candidate.json)／[候选B](../.local/test-real-finance-packet-8ec1bcd3949d418f9b73076d9f962c51/review-b/candidate.json)和各自MD逐字相同，candidate ID为`0e6fafd57f3575389b26bbed82a9e1f1ee778d5c6250dd78fa4daf63ba958afb`。每组candidate／MD／receipt分别为385,659／2,893／868字节，合计389,420字节；两receipt独立保存各自读取／写入时钟。CLI均输出`candidate_only`，完整原件重开、hash、原文件身份与aggregate16MiB边界分别核验。

六项blocker完整保留：实际开盘时段、开盘价与可得性、日历独立来源收据、公司行动as-of完整覆盖、执行规则审核及精确载荷金融用途复核均未建立。市场raw response未装入／定位，market receipt仅原行received_at，日历snapshot无独立receipt，公开文档只有引用hash且未重开。`financial_use=not_approved_by_packet`、`derived_business_export=not_granted_by_packet`保持，不生成批准或provider。

## 副本保持与进程收尾

副本target-before／after-a／after-b三份完整快照逐对象相等，覆盖69表、106保护及13序列状态，包括队列和操作表。源库有正常日常写者，只核对原身份及正常备份范围，不声称源库整体前后不变；没有停止日常API／Worker或消费复制队列。

10条原命令的进程／native均退出0；post-close原件确认10次BOOL关闭成功。目标会话0后，测试PG正常smart stop，原Popen与持有native均0，15432无listener。结果明确为`process_cleanup_confirmed=true`、`target_retained=true`、`database_removed=false`：真实恢复目标、归档和私有包继续保留供复核，没有DROP。进程正常收尾不等于删除数据。

## 回归、执行范围与未完成项

最终后端25330通过／5条件跳过／1510未选中，原85184→a3d96b退出0，见[全量日志](../artifacts/real-finance-packet-backend-amended-full-20261026.log)／[XML](../artifacts/real-finance-packet-backend-amended-full-20261026.xml)；200项定向原c7f8c4退出0，见[XML](../artifacts/real-finance-packet-focused-final-20261026.xml)。这些纯回归与真实链分别记录，不累计为金融覆盖。独立Windows底层31字节私有FD身份烟测只证明文件边界；其首个observer大整数codec记录失败保留，新case成功不改旧结果，也不冒充真实候选来源链。

正常CLI执行源码封存为`f37cc375…`，验收器为`3551166b…`；日常API／Worker启动身份仍为e633，8000／15433继续原运行，本轮没有迁移、服务重启、静态资产变化或UI验收。原helper、输入及旧证明保持封存。仍需逐项补齐上述实际来源／规则／用途依据，T15总项、真实金融批准和多日验证继续。

[最终独立原件审查](../artifacts/real-finance-packet-independent-audit-1137fb6f7c4145f39d77bdf8d399b7f2.json)原82547→cd8358退出0，重开553份原文件，含416项执行源码／helper、六项提案与修订provenance、正常归档／跨集群恢复、双CLI原件、三份副本快照和原进程关闭证据。归档release内部指纹另行验证；归档README与事后同步的当前README差异单列，不回填旧归档或把后续文档状态称为当时原件。该审查保持candidate-only范围及目标保留语义，不增加金融、Worker、多日或UI结论。

[命令语义／出生窗口补充](../artifacts/real-finance-packet-independent-command-supplement-7a02d85e618b4d7b87e0ff3136154d33.json)原8c6f2f退出0，另核正常backup／restore stdout绑定、两次packet精确argv、10个native的原出生窗口及保留目标目录；没有重新连接已停止的目标或扩大源库不变结论。
