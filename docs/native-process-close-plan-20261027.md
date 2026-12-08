# 本机进程句柄关闭与停止完成发布

## 问题与取舍

Worker控制记录已独立验收，但其“原返回观察”不能补证共享NativeProcess内部关闭。修复前close忽略CloseHandle BOOL并清空handle；构造／上下文清理异常还可能覆盖原异常。API和Worker的首次stop在两个进程句柄上下文退出前就保存completed并移除索引。

| 方案 | 效果 | 决定 |
| --- | --- | --- |
| 只检查CloseHandle | 关闭失败可见，但完成文件可能已经发布 | 不完整 |
| 关闭状态与停止发布顺序一起修正 | 先确认原两个句柄关闭，再发布完成；保留原业务协议 | 采用 |

仅修改platform/local_control.py中的NativeProcess与API stop，以及platform/worker_control.py中的Worker stop。不新增协议版本、迁移、依赖、服务或UI；原金融逻辑、停止授权、30秒客户端观察上界、60秒扫描和无限业务drain保持。

## 关闭与未知结果

- 显式声明BOOL返回；调用返回非零之后才清空handle并确认关闭。成功后的再次close幂等，不新增系统调用。
- False或调用异常保留原句柄及未知状态。一次未知关闭不自动再次调用CloseHandle，避免操作可能已释放／复用的编号；保留原资源归属，不建立无界全局登记表。
- 构造中途失败、上下文已有原错误时，尝试收尾但保留首个异常对象，包括KeyboardInterrupt和SystemExit；辅助关闭失败只标清理未确认，不输出私有对象或任意异常文本。没有更早主异常时，原关闭中断继续传播。
- 两个嵌套上下文都尝试关闭。不得因为第一个关闭失败而跳过另一个，也不能因后一个异常覆盖更早错误。

## 完成发布

首次stop继续在原持有句柄中核验身份、原退出0和结果。两个上下文正常结束后，才保存completed并核原索引归属、移除原索引；退出／关闭未知时保留STOP、result、索引和原未知，不自动重试或Kill。关闭期间若索引已替换，不能删除替换目标。

已有completed仍只核原完成，不补写或追认为新的BOOL证据。ready／启动发布的失败与部分原件单独回归，保留其未知结果；本模块不承诺ACL辅助函数或所有系统句柄的关闭证明。

## 验证顺序

先保存原源码与真实失败XML，再用实际方法和受控kernel反例验证False、异常、构造失败、双上下文、首异常／中断、完成发布与索引归属；这些无数据库的测试不称实际Windows故障。旧控制／Worker／journal回归保留原断言。

离线通过后，用新自有当前TEST数据库运行原正常API和两代research-only Worker，按原控制协议正常停止，核实际原生退出、BOOL、完成原件、完整PG允许运维差量及资源清理。实际资源仅由Root派发，不采用日常数据。前端及公开DTO未改，不重复前端全量或把旧浏览器证据标成新服务验收。失败的定义和后续通过分别保留，完整P0仍未完成。

## 当前验收

[独立有限验收](acceptance-native-process-close-20261027.md)通过：后端27921通过／6条件跳过；新0050空TEST库两代research-only及正常API、原完成重放、17原命令双0、20个外层当前Base真实after-call BOOL、10份完整PG捕获与精确允许差量、2HTTP和正常停止均独审完成。

R1在ready200原无Cache-Control时被错误验收假设拒绝，原unknown及API／PG的Popen null、native退出未记录保持；Root后来另按原票据正常stop和PGsmart，使用新持有句柄记独立证据。只修artifact按实际HTTP合同，生产health不改；R2用新库，不重标旧case。无新前端／全进程全部HANDLE关闭或任意同用户竞态原子删除证明。
