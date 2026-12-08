# 基金现金恢复命令与到期前后台重启验收

2026-10-23，本单元在新建自有 TEST 数据库通过实际恢复 CLI 和两次正常有限 Worker 验收。原未完成尝试、原三键及未来许可保持不变，重启未提前消费许可。全部业务时钟使用真实 UTC，未启动来源网络采集或 TCP API。

## 运行入口与资源

```powershell
backend/.venv/Scripts/python.exe scripts/accept_fund_cash_recovery_pg.py --run --process
```

仅显式 `--run --process` 分配本单元资源；原 `--run` 仍运行七项事务／ASGI 验收，不以新测试替代。进程阶段共用原90秒总期限；夹具父子共用原30秒 watchdog，CLI 单次最多12秒，正常 Worker 单次最多25秒，建库与清理另计。距下一计划必须严格大于180秒，否则拒绝开始本单元。

临时 PostgreSQL 17.11 实例正常迁移至 `0042_fund_cash_recovery`，65表／97保护／13序列。数据库为 `laicai_test_process_cfe44a45772a4624bebeef18411b5038`，本实例内 OID16384；数据库名、OID及所有权 marker 在操作前匹配，不采用已有端口或数据库。

原实例记录位于 `artifacts/fund-cash-recovery-cluster-6224e5f62e584ba980499484abdd4493/`。`junit.xml` 为1通过、0失败／错误／跳过，原 pytest 退出0；用例耗时13.467秒。用例原件位于 `artifacts/fund-cash-recovery-process-eccaab62f51a4fb493958a49a0df51ca/`。

## 实际进程与命令结果

测试夹具借正常 `sweep` 提交原 Started／pending，再由仅测试回调保留原 guard 子进程；它不是正常 Worker 或来源采集器。原父 PID48156 按控制退出23后，控制器持有原子 PID18228／birth 的独立原生句柄。此时真实恢复 `preview` 退出2，原正文为 `rejected/FUND_CASH_RECOVERY_REJECTED`，全库保持。确认子仍存活后，才发送释放控制；原子句柄确认退出0。

随后逐个启动未修改的生产模块入口，保留每次 stdout／stderr 原字节、哈希、实际时钟和原退出结果：

| 命令阶段 | 实际结果 |
| --- | --- |
| `preview` | 退出0，预览产生于13:40:44.349578 UTC，有效60秒 |
| `apply` | 退出0，13:40:45.187509登记原 request，计划为16:05 UTC／次日北京时间00:05 |
| `result` | 退出0，逐字段等于原 apply 结果 |
| 关闭现金开关后 `result` | 退出0，仍返回同一原请求结果 |
| 正常采集 CLI `--once` | 退出0，原正文严格为 `{"status":"not_due"}` |
| 两次 Worker 后 `result` | 退出0，仍等于原 apply 结果 |

两个正常 `--once --research-only` Worker 的原启动器 PID 分别为32348／11592，实际独立 run ID 为 `1346ff105ef44cbdaf088312c8c8e628`／`2604191e235340b785ac0697aafb10c9`。原启动句柄均退出0，原 Job 管理的后代分别确认结束；不能将启动器 PID 冒充内部 Python PID。两轮都完整保存15项扫描，现金阶段为 `returned`，核验结论为 `original_pending_unchanged`。扫描没有保存生产者返回载荷，因此不将它改称为 Worker 自报 `not_due` 或采集成功；实际 `not_due` 来自上表独立 CLI 原正文。

Windows venv 重定向器与实际 Python 可有不同 PID。夹具父、guard 子及独立 CLI 使用当前虚拟环境对应的 base interpreter；父／CLI 显式使用本仓库源码和锁定 venv 依赖，guard 子使用 `-I -S`、在运行时导入前准入。仍严格核对实际 PID，不放宽退出证明。正常 Worker 保持既有 venv 入口及原 Job 后代核验。

## 原状态与全库差量

原 attempt 为 `711d206b0994416da49f0b5e272c5bf1`，原 request 为 `c5b023cf07d143758828e7174e1e6287`。原尝试时间13:40:41.844205 UTC、原三键、guard身份及空来源头保持；授权只使事件数1→2，不改旧完成／next为null的含义。许可登记后，v2 始终为原 `in_progress` 加独立 `scheduled`，没有新 attempt 或 consumed。

各数据库写进程停止后，再取得完整表／结构／保护／序列指纹，防止把 RR/read-only 当序列快照；第一次中断取证时，guard子仍存活但不连接数据库。授权只改变 `fund_cash_recovery_events`；两次 Worker 只允许 `platform_metadata` 从4→24→24的逐键运维变化，以及 `procrastinate_workers_id_seq` 各分配一次。其余64张表、全部结构定义和97项保护、另外12个序列保持；综合schema指纹只随允许的序列状态变化，源表始终为空。最终原请求只读查询后的完整指纹与第二 Worker 后一致。

## 清理与失败原件

成功用例正常删除其自建库。实例关闭前再次独立确认数据库名和OID均不存在、系统库集合保持、无业务会话；随后 smart 停止退出0，原 postgres PID9876退出0。临时凭据文件删除，数据目录及一个永久 guard 保留。没有强制断开连接、按未知 PID 杀进程或操作日常0033。

首轮失败仍保留在 `fund-cash-recovery-cluster-43340442208641a58ce3b4a68762d33c` 与 `fund-cash-recovery-process-a1fb572762ff40c490166a563fb46f75`：原 pytest 退出1，未进入恢复 apply 或正常 Worker；原子进程退出证明不完整，因此数据库／guard保留，实例另经所有权核验后 smart 停止。补充记录为 `artifacts/fund-cash-recovery-process-failed-followup-20261023.json`。独立短进程复现了 venv 启动器 PID 差异，但首轮缺少其原 launcher PID，不据此断言唯一原因。修复后使用全新实例和数据库通过，未重写失败原件。

## 回归与验收边界

新增／扩展的夹具、状态核验器、控制器及运行脚本纯检查共164项通过；最终后端非集成19106项通过、1449项未选中，脚本全量188项通过，范围重叠不相加。两条原 Starlette 弃用警告保留。Ruff及864个Python文件格式检查、`git diff --check` 均通过，原断言和期限保持。本轮未修改生产逻辑、前端、依赖或迁移；此前[严格v2同页验收](acceptance-fund-cash-recovery-status-20261023.md)保留其自身范围，未将旧构建截图算作本轮新验收。

原七项事务／ASGI模式也在另一个全新实例完整重跑通过，原 pytest 退出0，7个自建库名／OID均已核验清理、实例smart停止。原件为 `artifacts/fund-cash-recovery-cluster-fd0a41f1c03f46999af066ccf33571c4/receipt.json` 和 `junit.xml`；该模式仍使用合成业务时钟，不作为本单元自然到期证明。两种模式使用同一已冻结 runner，`planned_execution_scope` 只说明计划，不代替原用例／退出结果。

最终非集成、脚本及164项纯检查原件分别为 `artifacts/fund-cash-recovery-process-backend-final-20261023.xml`、`fund-cash-recovery-process-scripts-final-20261023.xml`、`fund-cash-recovery-process-offline-final-20261023.xml`。源码冻结及末轮汇总分别为 `fund-cash-recovery-process-source-freeze-20261023.json`、`fund-cash-recovery-process-final-checks-20261023.json`。

本单元不等待16:05 UTC，因此没有消费未来许可、新来源采集、自然到期、持续多日、TCP／浏览器链路或备份恢复结论。首轮未知结果、日常0033与真实金融权限均未改。下一步单独验收自然到期的一次消费和之后的重启保持，不能移动计划或覆写生产时钟。
