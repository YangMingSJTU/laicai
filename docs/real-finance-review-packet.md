# 金融来源工程待审资料包

当前合同为`real-finance-review-candidate/v2`，把已封存的510300行情／日历／策略及精确匹配的日历采集收据整理成私有工程候选。输出始终为`purpose=candidate_only`；文件生成不会增加金融批准、真实模拟能力或业务衍生导出许可。新版完整非集成后端回归25639通过／5条件跳过／1519未选中，[真实隔离链及原件独审](acceptance-real-finance-review-candidate-v2-20261026.md)已通过；另新集群的空库拒绝、实际只读事务拒写两项PG边界均实测通过、零跳过，正常停止及独审完成，统计与来源链分开。

## 原输入与读取边界

正常CLI只接受明确的`XSHG:510300`、原snapshot ID、配对的view context和日历receipt ID，没有隐式latest或失败后回选旧成功。一个RR／READ ONLY事务读取固定快照、完整成员、原日历十列和精确收据四列；核对目标六身份、当前许可、原发布／策略，重算固定5／20结果及原seal。

必须满足`DataSnapshot.calendar_id == receipt.calendar_snapshot_id`，并从完整SDK stdout重新解析metadata、重建完整日历后逐字段一致。相同年度／交易日列表不足以建立关联；旧快照不能搭配另一次采集的新收据。登记钟保留为原数据库INSERT时点，可以晚于快照cutoff，不冒充commit或证明当时已经持有收据。

保留完整成员，而非只导出参与末段均线的20行。日历收盘时点、来源规则完成、原行接收和候选available_at分别保存。读取／文件创建时钟只写入独立receipt，不能把导出时刻称为新的行情收据。

## 正常CLI与私有文件

在仓库根目录使用原私密数据库配置。`$snapshotId`、`$viewContext`与`$receiptId`必须来自正常采集／研究形成的同一原日历关联；`$newPrivateDirectory`为已有、已核验私有父目录下的新叶子目录：

```powershell
uv run --project backend python -m laicai.execution.real_finance_packet_cli --help
uv run --project backend python -m laicai.execution.real_finance_packet_cli export --instrument XSHG:510300 --snapshot $snapshotId --view-context $viewContext --calendar-receipt $receiptId --output $newPrivateDirectory
```

默认／help无运行时IO。正常导出只在事务、Session和pool清理确认，并完成私有文件重开后输出`candidate_only`及内容ID。安全stderr先于运行时导入配置，任意直接打印被丢弃；失败仅给闭合诊断，不输出成功ID。

| 文件 | 内容 |
| --- | --- |
| `candidate.json` | canonical v2载荷，含完整原成员／日历／SDK采集收据、原时钟、目标身份及五项blocker；SHA256即candidate ID |
| `review.md` | 原引用、时钟和缺项索引，不复刻逐行价格 |
| `receipt.json` | 原载荷／摘要hash与独立读取、创建、核验时钟 |

三文件合计最多16MiB。写入独占创建并fsync；原文件身份贯穿创建及最终重开，父／根身份同时核验。已有目录不收养、不覆盖、不修ACL；失败保留部分文件，新一次操作须选择另一新目录。同一目标、固定选择和精确收据的重复导出内容ID相同；原登记钟进入内容ID，读取／文件创建钟只进入独立receipt。当前解码器只接受v2；此前v1实际文件及其原ID保留，不改写原件。

## 原件缺口与下一步

当前资料明确保留以下缺项，不用文件生成替代审批：

| blocker | 待建立依据 |
| --- | --- |
| `OPENING_SESSION_EVIDENCE_NOT_ESTABLISHED` | 实际开盘时段依据 |
| `ACTUAL_OPENING_PRICE_AND_AVAILABILITY_NOT_ESTABLISHED` | 实际开盘价及其可得时点 |
| `CORPORATE_ACTION_ASOF_COVERAGE_NOT_ESTABLISHED` | 按原时点核验的公司行动完整覆盖 |
| `EXECUTION_RULES_NOT_REVIEWED` | 执行规则独立审核 |
| `FINANCIAL_USE_REQUIRES_INDEPENDENT_EXACT_PAYLOAD_REVIEW` | 精确载荷的独立金融用途复核 |

日历收据包含原请求范围、父进程请求／接收钟、SDK解码stdout完整字节及hash。它不是上游网络wire原文；行情raw response仍未装入或定位，行情收取仅保留原行received_at，公开文档仅保留引用hash、未重新打开。原访问、保留、用途和导出限制继续适用；真实provider／批准注册表仍未开放。

v2正常两次metadata采集、一次研究Worker、193行初始化观察、两次稳定导出与错配拒绝见[当前验收](acceptance-real-finance-review-candidate-v2-20261026.md)。原TEST数据和两套私有输出保留，PG已正常停止；这不是formal或真实金融执行。

此前v1正常真实来源至私有文件的有限结果见[原验收](acceptance-real-finance-review-packet-20261026.md)，其f37／六blocker／69表原件保持原范围。日常API／Worker的0047／be5启动事实见[运行验收](local-current0047-runtime-20261026.md)，与当前新版CLI的7a源码和验收分开记录。
