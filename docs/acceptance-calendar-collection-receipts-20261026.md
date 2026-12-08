# 日历采集原件收据有限验收

2026-10-26本地时间，本模块完成正常来源采集、0047原子登记、精确读取及正常产品备份／恢复的有限验收。范围为CLI／数据库；没有启动API或Worker，没有验证0047页面，也没有切换日常0046／e633服务。

## 原运行与封存

原父会话`40849`最终`5e1d42`退出0；私有实例为`.local/test-calendar-receipt-ece53ed9afd44028a795291edba409e7`，原`result.json`状态为`finite_calendar_receipt_chain_verified`。运行窗口为2026-10-25 **19:49:23.016777至19:50:22.579303 UTC**，即10-26北京时间03:49至03:50。

执行源码为`be5b94bd924bf847c183ff0c1c24d72b5034af07f4f9f522ea54bbfa288747d6`，415项输入文件及实际工具hash初终封存。验收器为`e3eff85d737f95c517503d9e69c265fb3f5aec46c365762f8e8cd87bbaf2162f`；其41项纯回归和本次实际运行分别留档。Root已重开主链原件；另有[604份稳定原件及443份ZIP文件独立终审](../artifacts/calendar-receipt-independent-audit-9d07107636894e6595535d1b5e2d6f10.json)（原`93576→9de101`退出0，SHA`e82d7227e9a716344d71b6cbcc66bd83c727374b95eb25cbc87ee62110c12ed1`）与[收据／时间／差量语义复核](../artifacts/calendar-receipt-semantic-audit-f8e830362a3b409d82eb53ace4773a7f.json)（原`ea7a05`退出0，SHA`3eaa5fa186f44f3edbd0c5350297ffe759e8b07e52abfb525a997fb10bce9196`）。这些新审计不修改原case或归档。

## 正常采集与原时间

只有一次正常`calendar_receipt_cli collect`访问来源；正常SDK输出包含基本资料1行、2026年日历365行，重算得到242个session，首末为01-05和12-31。SDK解码stdout原件为**19142字节**，SHA256为`60a03ba7540ee82687372d8f5c89b5e201222a19d3417ddfa4b0d54af0d875ff`。这是SDK解码JSON字节，不是上游网络wire、价格原件或公开文档重新接收证明。

| 原字段 | 实际UTC时点 |
| --- | --- |
| 父进程`request_started_at` | 2026-10-25 19:49:52.591168 |
| 完整stdout`received_at` | 2026-10-25 19:49:56.930071 |
| 日历`as_of` | 保留上述`received_at` |
| 数据库`registered_at` | 2026-10-25 19:49:56.990008 |

`registered_at`是INSERT的数据库时钟，不能称为commit时间。精确读取的起止和checked时钟在各次原CLI窗口内；源端重读和恢复重读均未刷新这些原时钟。

收据ID为`af047b9124343f6f999f87a1c2696558e5ef418ae794d73bea54931007ed0b70`，原日历ID为`bab67323c0433e6dce92ecc4221a26f4e3cc1d44846b79c11fe45a46a2c8f261`。三次正常inspect实际stdout合计133422字节，分别完整解析并重算原载荷／日历seal；源、幂等重读和恢复目标的receipt及calendar精确相同，数据库身份和本次读时钟单独核对。

## 事务差量与失败边界

所有快照均完整读取**70表／108项正常保护／13序列**。首次采集仅允许以下差量，其余表、保护及序列保持：

| 表 | 采集前后 |
| --- | --- |
| `calendar_snapshots` | 0→1 |
| `market_calendar_collection_receipts` | 0→1 |
| `instruments` | 2→2；原driver运行期逐字段准入仅510300正常元数据／本模块拥有的能力更新 |

保存原件包含采集前后Instrument整表hash／count，未另存两份完整原行dict。因此三表差量和后续完整70表保持可从保存原件重核；name、verification、daily_bars／research等逐字段结论来自封存driver当时的`admit_collection_delta`成功，不能称为事后独立重演原行。此边界原样保留，不重连SQL补采或回填本case。

同一capture再次走正常存储入口，没有新网络请求，ID、登记时钟和完整数据库快照保持。采集后的源与恢复目标共7份完整快照精确相等。

独立负例在正常事务before_commit钩子内实际观察到品种、日历和收据已写入本事务，然后受控失败；负例库before／after完整快照相同。该例复用实际capture，不另造来源或重标合成采集。另7项实际PostgreSQL存储测试使用合成输入，分别核不可变历史、错误原件与原子性；它们不替代正常来源证据，7个临时测试库独立确认清理。

## 正常备份、恢复与原退出

正常产品CLI完成init／create／inspect／restore。归档`7f4d8b0c33af47239ea708864742e2bc`的数据库dump为476610字节，application ZIP为1946975字节。inspect结果仍保留`toc_only`语义；本轮随后确实正常恢复到另一个当前0047目标，核新六身份和原immutable内容，不将TOC检查单独当恢复证明。

ZIP共444成员（443份release文件加manifest），逐份原字节／长度／SHA核对，完整backend运行文件／迁移／配置与输入封存一致。旧日常31份前端资产原样进入归档并核hash，明确标记`old_daily_ui_included_not_validated_for_schema47`；没有运行或验证该包的0047页面。归档README保留当时113051字节及SHA`ce32bed8145ac3a590b2edaedc4257c8c6d848466482a74d14dcb63dfe2311f7`，此后文档更新不回写归档。

16项顶层命令（含标准venv bootstrap和原PostgreSQL）均原Popen／held-native退出0，16次原native句柄CloseHandle的BOOL均确认成功。正常smart-stop后原PG退出0、15432无监听、owned client sessions为0。四个主目标库及归档保留，`database_removed=false`只指这些主目标；不据此声称上述7个临时合成测试库也保留。

## 回归、历史结果与局限

最终非integration后端原`26862→273159`为**25581通过／5条件跳过／1517未选中**，见[完整XML](../artifacts/calendar-receipt-backend-amended-full-20261026.xml)。首轮原`10242→3b3fac`的451失败／131错误／24963通过及[原XML](../artifacts/calendar-receipt-backend-full-20261026.xml)保持；旧0046纯夹具与当前0047产品边界的耦合按显式历史测试上下文修正，没有降低产品0047准入、跳过原断言或改写旧harness／proof。

本轮在拥有明确身份的TEST目标核正常真实metadata，不是对日常库的迁移或重启。来源审批／金融注册表前后保存原件一致，Instrument非本模块cap保持属于上述运行期逐字段准入结论；旧packet-v1没有自动引用新receipt，六项blocker不解除。实际开盘／价格可得性、公司行动覆盖、执行规则与金融用途复核继续；没有0047 UI、Worker、自然刷新、多日、完整T15或完整T20结论。正常用法和证据定义见[模块说明](calendar-collection-receipts.md)。
