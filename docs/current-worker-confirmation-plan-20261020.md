# 当前版 Worker 非空确认与重启验收方案

## 本轮取舍

T18需要实际后台处理，而既有历史v7脚本已在调用Worker前直接完成所有财务步骤，不能原样用作进程验收。当前日常0033库仅运行研究Worker，真实金融来源与许可未齐，不能在该库造账户或放开真实模拟。

| 路径                               | 可行性与效率                | 当前架构/约束                                           | 风险与不足                                       |
| ---------------------------------- | --------------------------- | ------------------------------------------------------- | ------------------------------------------------ |
| 继续有限直接调用金融服务           | 高、快，复用既有TEST夹具    | 不改生产，兼容当前冻结约束                              | 只能证明服务函数，不能证明队列/独立进程/重启     |
| 新自有TEST库、真实Worker处理原订单 | 可行，新增小型准备/进程工具 | 原Worker与确认扫描/消费者不改；独立TEST来源，不接日常库 | 需真实进程权限；隔离、精确停止及失败清理必须实证 |

选择第二条。先做T18A“双方原订单确认+一次重启不重复”，再做非空行动、估值、比较及当前版本实际备份恢复；不复用旧库名、旧manifest或改旧账户绑定。比较不涉及历史兼容投入。

## 准备与运行边界

- 只有两个显式opt-in开关同时为1才允许建库或启动。专用admin URL只能是loopback15432、laicai角色、逻辑test占位库，无query覆盖；工具实际仅连接postgres及新随机owned库。
- 从template0正常迁移到当前精确0040，核对数据库名/OID/owner/COMMENT、62表、实际保护触发器和当前金融环境。六项外采/监测全部关闭，清除继承代理、PG与Python路径覆盖。距下一合成收盘不足300秒时在建库前拒绝；实际启动前再次核对90秒总Worker预算及10秒余量，不修改时钟。
- 全新TEST日历与正常注册发布：20预热、正式观察、已结束执行会话、未来覆盖。仅准备时使用明确合成时钟，保留原延迟/截止；双方各提交一笔`accepted`（已提交、尚未确认）订单，不确认、不执行行动或最终估值。缺开盘证据的确认尝试才会进入`pending`，不混淆两种状态。
- 实际UTC登记fixture开盘收据，在截止后暂停策略，原锁定订单继续保留。报价/日历/空行动覆盖全部是明确TEST工程输入，不是真实市场无行动证明。
- 专用子入口只安装detached TEST公司行动输入，调用原`laicai.worker.main()`；不改时钟、扫描周期、生产者、注册观察的real模式、确认算法或冻结源码。
- 持有直接base Python进程，以`-I -S`和明确src/tests/purelib路径装载，不执行`.pth`；禁止按端口/所有Python停止。日志1MiB硬写上限，读取块64KiB，等待与线程join均有上限；spawn后构造失败也回收所持句柄，退出不能确认时保留库。原日常8000/5173/研究Worker、保留库和PostgreSQL不调整。

## 验收条件

1. 启动前双方仅`accepted`、费用为0、余额100000，原注册观察/发布/订单/开盘收据精确绑定。
2. 第一实际Worker消费后，策略300份/费用30/现金69970，独立基准900份/费用90/现金9910；各一条成功确认事实、成功run/attempt与同一原收据。核对真实处理时间、专用健康任务终态和完整14项v4扫描，returned本身不算成交成功，不据此声称所有队列任务成功。
3. 空闲后仅停止该测试Worker，重新启动同一当前代码，消费一个新健康任务，取得不同run及独占presence；订单、账户修订、事实、费用、确认run/attempt和固定JSON/CSV导出指纹保持。
4. 结束后停止自有进程；关闭已归还的父测试连接池后，只读确认测试子连接退出，再核原财务指纹。只有随机库名字/OID/owner/COMMENT仍匹配才正常DROP，不强制断连；无法确认子进程/连接退出时，仍核所有权但明确保留库，避免其尚未连接时误删。过程与脱敏回执保留，失败不覆盖旧产物。

Worker两轮共用90秒观察期限，建库/迁移及有限停止/join/连接关闭/清理另计。用户已答复“测试这种操作你自己决定就可以，不需要问问”；后续此类自建隔离库、有限测试进程及自有清理自行安排，不据此操作日常数据、扩大真实模拟许可或绕过执行策略。当前0040复验已独立完成，原0033历史结果保留原版本。

## 当前0040复验

2026-10-23[当前头实际验收](acceptance-current-worker-confirmation-current-20261023.md)通过：新自有0040／62表／91保护，两Worker确认双方原订单并完成一次重启，26阶段及原订单／金融重放核验正常，测试进程、库及会话独立确认清理。运行前补严原unknown不被dispose／checkpoint次级异常盖住的保库优先级，4项红绿及五文件465离线通过；未改生产金融源码、时钟、扫描周期、依赖或日常0033。只有最终initial／final与原oracle判定，不冒称持久保存了各中间快照或全部journal。

## 离线实施结果

实现仅在`backend/tests/`：独立准备夹具、受控进程工具、有限协调入口及三份测试；既有随机库工具增加显式闭合错误码的保留选项，默认清理行为不变。没有生产金融源码、迁移、依赖或日常配置变化。

最终同次离线回归 **614通过、1项integration未选中，4.26秒**：准备夹具59、协调79、进程支持102、隔离库生命周期44、既有Worker/确认/旧chain330。所有Popen/数据库操作为Mock，纯核算使用实际kernel/summary；两个既有Starlette/anyio弃用提示保留。未选中不计通过，未称全量后端回归。见[最终JUnit](../artifacts/current-worker-confirmation-offline-accepted-20261020.xml)。

复核修正了几个真实路径问题：`frozen`/`frozen_cash`字段混用；RR/只读审计误用`FOR UPDATE`入口；父池第二条idle连接被误算为残留子进程；spawn后构造失败未回收；跨收盘启动窗口不足。父审计现在用plain SELECT、完整`_reconstruct`及纯`account_exports.document`，不移除只读约束。字段失败[红测](../artifacts/current-worker-confirmation-fixture-contract-red-20261020.xml)和最终绿回执均保留；其他问题来自静态复核，不冒称已在真实PG复现。

默认运行三份新增`test_current_worker_*`文件只做离线测试，**不会**因设置数据库URL而隐式启动Worker。真正运行使用`backend/tests/current_worker_confirmation_acceptance.py`，要求本次明确授权、两个opt-in均为1及专用`LAICAI_CURRENT_WORKER_TEST_ADMIN_URL`；逻辑库名固定为`laicai_test_worker_confirmation_admin`，无需创建或访问这个占位库。凭据仅通过私密环境提供，不放argv或文档。产物新建于`artifacts/current-worker-confirmation-<UTC>-<uuid>/`，不收养已有目录/数据库。

上述614项是收到答复前的离线结果，不包含真实运行。冻结descriptor中的`worker_started=false`只记录准备阶段；实际运行的独立receipt才可记录真实处理与受控重启结果，不重标旧描述。

## 实际准备诊断

收到用户答复后，首次[实际回执](../artifacts/current-worker-confirmation-20261020T125101Z-0fdc3b143b644f83b2af3b13171f5dd5/receipt.json)为generic失败，只有失败状态，未保存阶段/身份，不能事后补填具体错误或清理结论。随后只读集群元目录未见任何随机`laicai_test_process_*`库，这只能说明查询时无残留，不能追溯重标原回执。

工具补充固定阶段、立即封存的`identity.json`、不可覆盖progress文件，以及闭合异常类型和最多8个项目相对代码位置。不保存异常文本、参数、局部变量、原始SQL或凭据；启动/退出/清理未知保持未知。294项离线通过，另有148项独立复核，无实际进程/数据库操作，见[诊断回归](../artifacts/current-worker-diagnostics-offline-20261020.xml)。观察deadline与原ownership/失败保留守卫不变。

第二次[诊断回执](../artifacts/current-worker-confirmation-20261020T130256Z-a2e1e8655232464db924bbe1eb1ae0e2/receipt.json)在`fixture_preparing`、`prepare_submitted`的Instrument flush处报数据库错误。此时新库已正常0033/53表/67保护触发器，双方订单尚未准备、Worker明确未启动；本次自有库正常删除已确认。合成symbol长35，超过既有`String(32)`，已仅将token片段20→17、补真实ORM长度回归；[62项夹具测试通过](../artifacts/current-worker-fixture-symbol-offline-20261020.xml)，不改生产约束。

第三次新库实际运行于UTC13:07:58–13:08:07通过：实际Worker41528确认双方原订单，停止后36632完成不同健康任务和独立run；双方账本及策略固定两导出一致，测试进程和库清理已确认。仅T18A有限验收，详见[实际结果](acceptance-current-worker-confirmation-20261020.md)，不替代日常金融后台或T18总项。

最终完整非integration后端[9376通过、1314未选中](../artifacts/current-worker-confirmation-final-backend-20261020.xml)，覆盖上述资料纠偏、诊断和夹具修复，保留两个既有框架弃用提示。实际独立进程验收不靠该离线总数推定。

## 不包含的结论

合成准备不是实际UTC提前下单；一次有限重启不是持续多日。此单元不覆盖分红拆股、估值/收益比较、当前版本备份恢复、真实来源许可或T18总项，不能用旧七日14估值/8点报告替代。完整T15仍缺真实开盘、完整行动区间及当前交易规则的独立来源合同。
