# 日历采集原件收据

本模块为正常 BaoStock 元数据采集保留独立原件，提供显式采集和精确收据核对。正常来源→0047原子登记→精确读取→正常备份恢复的[有限验收](acceptance-calendar-collection-receipts-20261026.md)已通过。没有新增页面或HTTP接口；日常API／Worker随后已按[独立运行验收](local-current0047-runtime-20261026.md)升级至0047／be5b94。该次切换不执行额外来源采集，也不为旧日历补造收据。

## 证据范围

正常transport保留SDK子进程输出的完整JSON字节、请求范围及父进程时钟，证据级别固定为`SDK decoded stdout JSON`，合同值为`evidence_level=sdk_decoded_stdout_json`。内容是510300基本资料和当前已审2026年日历，不是上游网络原始响应、行情价格原件或独立公开文档。

`baostock-metadata-capture/v1`载荷含原stdout的Base64、字节数、SHA256及解析后metadata摘要。原stdout最多2MiB，canonical载荷最多4MiB。内容hash即收据ID；重放同一载荷不刷新原时钟。一个类型正确的对象或合成夹具本身不证明发生过实际采集。

## 存储与时间

实现头`0047_calendar_receipts`新增`market_calendar_collection_receipts`：`id`、`calendar_snapshot_id`、`registered_at`、`payload`四列，外键绑定原日历快照并禁止更新／删除。当前70表／108项正常保护／13序列已在独立目标核验；此前69／106／13验收保持原版本范围。

| 字段 | 含义 |
| --- | --- |
| `request_started_at` | 父进程启动本次SDK请求前记录的UTC时点 |
| `received_at` | 父进程完整收取原stdout后、解析前记录的UTC时点 |
| 日历`as_of` | 保留本次`received_at`，不是来源发布时点 |
| `registered_at` | INSERT使用数据库`clock_timestamp()`记录，**不是commit时间** |
| `checked_at`、读取起止时钟 | 本次精确核对与资源收尾时点，不替代以上原时钟 |

正常新采集将原日历、元数据和收据放入同一事务。已有CalendarSnapshot及其seal不改写；没有capture字节的旧字典调用不会生成收据，不为旧快照补造来源证明。

## 显式CLI

在仓库根目录使用已明确核验、正常升级至0047的目标和原私密`LAICAI_DATABASE_URL`配置。日常目标的切换见上方独立运行记录；每次执行仍须核实目标及来源／日历审批，不从旧收据或CLI示例推断授权。

```powershell
uv run --project backend python -m laicai.market.calendar_receipt_cli --help
uv run --project backend python -m laicai.market.calendar_receipt_cli collect
uv run --project backend python -m laicai.market.calendar_receipt_cli inspect --receipt $receiptId
```

默认／help不加载运行时或连接资源。`collect`要求原有`LAICAI_MARKET_COLLECTION_ENABLED=1`及来源／日历批准；先完成RR／READ ONLY目标预检，核0047、新表及数据库名／OID、所有者／OID、marker和集群system identifier，闭合资源后才访问源。写事务再次绑定这六身份，再独立精确重开收据。正常元数据发布仍包含既有品种／日历更新；该命令不是仅写一个孤立凭证，也不授予金融权限。

`inspect`只核指定64位小写hex ID，不提供latest或坏记录回选。它在独立RR／READ ONLY事务中读取四列原收据和十列完整日历，重新解析载荷、重算日历seal，并核原登记时钟；不访问源、不锁业务行、不flush或入队。即使采集开关关闭，也可核对保留证据；结果同时列明当前来源批准状态与`financial_use=not_approved_by_receipt`。

两种命令都在事务、Session、连接和pool确认收尾后才输出成功结果。owned pool全生命周期的ERROR只保留布尔见证；安装／卸载见证、清理或原事务未知时只输出静态`unconfirmed`，不输出成功ID。此时数据库可能已经提交，不能据失败诊断宣称回滚。

## 当前验证与剩余工作

reader／CLI的64项纯边界回归及格式检查通过，覆盖实际目标错配、旧结构、完整原列、坏载荷、取消／首异常保留和被吞掉的pool ERROR；transport与存储另有独立纯回归。最终非integration后端25581通过／5跳过。正常独立目标中，一次实际SDK采集保留19142字节，365日元数据重算242个session；正常inspect、同capture幂等、受控事务失败和正常备份恢复通过，16项顶层命令双退出0，四主库及归档保留。7项合成PG测试与真实来源分别留档，不相互替代。

原[工程待审资料包](real-finance-review-packet.md)的f37真实有限链保留。其读取器后来补强的完整pool生命周期见证有217项纯回归，不构成新的实际phase1链。新日历收据不会自动接入旧packet-v1或消除其六项blocker；开盘证据、公司行动覆盖、执行规则、精确金融用途审批、Worker及多日运行继续待验。
