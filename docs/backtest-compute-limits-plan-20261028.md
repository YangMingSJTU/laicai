# 回测计算资源边界首切片

日期：2026-10-28。状态：设计，尚未实现、测量或启动验收资源。Root已选择 **Windows 自有 Job 内的纯回测子进程**；Linux 首切片明确拒绝新计算，不回退原进程。本文不勾选完整策略资源约束、P0父项或T19，也不改变真实资料、模拟执行及衍生导出的许可。

## 当前边界与选型

本方案对应原PRD 15.2“策略运行设置执行时间与资源上限”和 [TODO](../TODO.md) 的策略执行资源约束补项。当前实际调用链如下。

| 源码 | 已有约束 | 不能由此推出的结论 |
| --- | --- | --- |
| [backtests/jobs.py](../backend/src/laicai/research/backtests/jobs.py) `claim/matches/publish` | 5分钟lease、attempt/token、原run行锁、发布时重核研究及数据集许可；最多3次尝试，原1分钟重试 | lease到期不会中断正在运行的Python计算 |
| 同文件 `execute` | 取消回调最多按250ms间隔查询原run；回调发现超过240秒则停止 | 当前240秒检查依赖engine主动回调；输入解析、单轮卡住、最后一次回调后的计算及`report_to_dict`没有独立强制截止 |
| [backtest/engine.py](../backend/src/laicai/research/backtest/engine.py) `run_backtest/_run` | 两个已登记规则、原Decimal上下文、金融核算、冻结报告；在历史时钟循环入口检查取消 | 不是任意代码沙箱，不能靠循环回调限制阻塞调用或进程内存 |
| [backtest/types.py](../backend/src/laicai/research/backtest/types.py) | bars最多5000，dividends/splits各1000；精确字段、金额字符串和原时间 | calendar的5500上限在engine `_validate`，晚于`input_from_dict`全量构造；这些不是传输前内存配额 |
| [platform/tasks.py](../backend/src/laicai/platform/tasks.py)、[worker.py](../backend/src/laicai/worker.py) | 队列并发1，实际同步任务在线程执行；presence持有原数据库会话；扫描另在线程执行 | 不能中断同步任务，不是主机或全部策略计算并发上限 |
| [predictions/jobs.py](../backend/src/laicai/research/predictions/jobs.py) | 扫描直接在原事务调用发行/评估 | 不经过回测队列，不能声称被本切片保护 |
| [registered_observation_jobs.py](../backend/src/laicai/research/strategies/registered_observation_jobs.py) | claim/publish原窗口与修订门禁，prepare在事务外 | 注册观察、账户信号及读取重算仍需后续分别设计 |

比较过三种办法：

| 方案 | 实施与兼容性 | 风险与取舍 |
| --- | --- | --- |
| 补合作式检查、信号量、输入限制 | 最少代码，保留线程模型 | 无法停止卡住的计算；仅可作为辅助，不满足硬资源边界 |
| **只隔离纯回测计算** | 在原claim与publish之间接入；金融四文件、manifest及报告不变 | 需真实验证Job、IPC及未知收尾；边界清楚，已选 |
| 给整个Worker容器设置资源限制 | 部署配置较少 | 影响扫描和其它任务，不覆盖当前Windows入口；现Compose没有这些配额，不能作为已有能力 |

首切片只接 `research.backtest → backtests.jobs.execute`，不在`registry.evaluate`全局加钩子。`kernel.py`、`backtest/engine.py`、`backtest/types.py`、`strategies/registry.py`的文件制品、CODE_HASH、旧frozen IDs、输入和计算公式全部保持。已有报告读取、取消和导出许可仍走原入口。

## 预算与归属

1. 原 `claim` 成功后、冻结环境复核和输入编码之前，记录父进程单调钟`t0`，唯一截止`D=t0+240s`。等待本Worker计算slot、编码、启动、child导入/解析/计算/序列化、接收与父准入、launcher/base退出、IO线程归还及本次句柄关闭均计入。不能在child启动后重置截止。
2. 保留原5分钟lease、attempt/token、3次尝试、1分钟重试、原UTC业务时钟、250ms取消查询间隔、Worker 60秒扫描及无限业务drain。单次SQL现有3秒statement_timeout不等于取消检查的250ms响应SLA。
3. 成功必须在D之前完成全部计算资源收尾，并在父发布入口再次检查。到D仍未具备成功条件便永久拒绝此结果，只结束本次新自有计算Job；超时后的实际收尾时间单列。不能承诺操作系统在240.000秒时所有资源必然消失，也不能把后续收尾当延长成功期限。
4. 单个`BacktestComputeOwner`在该Worker内统一拥有一个slot，状态为`idle / active / cleanup_unknown`，编码前reserve。`active`或未知不能被业务failed、Future.cancel、队列返回或lease变化释放。
5. `idle`只在本次Job.active=0、原launcher/base已退出、全部IO/截止观察线程实际结束、所有自有句柄after-call BOOL及流关闭确认后恢复。未知保留原引用、诊断和slot，禁止下一次spawn，不重试不确定的close。
6. Worker原pool、presence和engine仍尽量全部收尾；在现`_outcome`/`control.finish`之前加入owner空闲确认。失败并入原cleanup_failures，原primary优先，不发布正常停止result/completed。不把计算问题伪称engine已关闭或改旧CLEANUP DTO。不得硬结束Worker/API。

这个slot是本Worker内的统一归属，不是跨数据库、跨Worker或整台机器的配额。进程崩溃、退出触发KILL_ON_JOB_CLOSE只是兜底，不能当作已观察到全部子进程退出。不能通过重启清空unknown后宣称已收尾；异常现场须保留原件并独立核旧进程归属/结束。跨父进程的自动恢复、主机总配额不在首切片验收声明内。

## 冻结环境与子入口

固定正常解释器及模块入口：`backend/.venv/Scripts/python.exe -I -B -m laicai.research.backtests.compute_child`。不接受调用者提供模块名、脚本、算法对象、`fixture_evaluator`或pickle，不改`sys.prefix`，不以sys.path插入代替venv。

子进程仅导入engine/types/kernel/registry及小协议模块。这条数学导入闭包当前为stdlib；不能因锁文件间接安装pandas/NumPy便宣称本次启动了BLAS线程，也不能把service、jobs、task app、provider一并导入child。Windows venv实际有launcher/base两进程且launcher自己使用Job，须以测量证实本机进程树。

父仍调用原 `service.environment_manifest()`。它精确冻结Python/implementation、pydantic/sqlalchemy/psycopg版本、uv.lock原字节SHA、四个数学源文件及原execution/strategy hash，不包含OS资源后端或配额。child通过独立小纯校验器复算**同一配方、同一字段与散列规则**，仅查询安装元数据，不导入service/ORM来获取版本。测试必须逐项等于原函数，漂移则拒绝；不得悄悄扩展金融manifest。

资源策略单独用`policy_id`绑定新计算模块/后端制品、协议版本及本次固定限额。它不进入旧金融environment、report或其ID。父启动前及发布前核已加载资源实现与当前文件一致；不热替换旧计算实现。

child环境只保正常解释器运行所需的OS白名单，移除DB URL、PG变量、所有LAICAI配置、provider凭据、用户Python路径及代理配置。不得继承原数据库连接、队列连接或额外句柄。Job限制不是网络/文件沙箱；本阶段靠固定已登记实现、窄导入、无业务凭据降低接触面，不声称能安全运行用户代码。

## 有界私有协议草案

本节为待Root审定的内部v1合同，不是HTTP DTO或已存在收据。所有字典闭合、重复键拒绝，整数不接受bool，哈希为lowercase64，run_id为canonical UUID，request_id为随机32hex，attempt为原1..3。未知字段/类型直接拒绝，无旧协议兼容分支。

请求exact8字段：

| 字段 | 规则 |
| --- | --- |
| `contract` | `backtest-compute-request/v1` |
| `request_id` | 父为本次spawn新建，不能复用上一attempt输出 |
| `run_id`, `attempt` | 原claim引用；不传原token，原token只由父持有 |
| `policy_id` | 父已选且已落实的资源策略Hash64，不允许child提高限额 |
| `input_wire_sha256` | 按新传输编码对原`input`字节计算的SHA |
| `environment` | 原ticket的完整金融environment，不改字段/值 |
| `input` | 原`ticket.request.input`完整字典，不抽样、截断、改金额或重锚时间 |

回复exact11字段：`contract, request_id, run_id, attempt, policy_id, input_wire_sha256, environment, outcome, reason_code, result_wire_sha256, result`。

- contract为`backtest-compute-reply/v1`。`outcome`仅`computed / rejected / failed`；环境验证尚未完成而失败时environment可空，成功则必须是实际复算且与原ticket完全相等的manifest。
- `computed`的reason为空，result为原`report_to_dict(run_backtest(spec))`，result_wire_sha256为独立传输SHA。正常历史`completed`和原允许的`incomplete`不被重新解释，`cancelled`及部分结果不准发布。
- `rejected / failed`的result及其SHA为空，reason只取服务端静态闭合码。只保原已审查异常类别映射，不输出异常文本、堆栈、路径或输入片段。child不猜父取消、lease失效或OS内存超限原因。
- run/attempt/request/input/environment/policy必须全部对应本次原请求。金融input_hash、report_hash、最终report记录ID与wire SHA语义不同，不强求相等或混用。

传输采用固定长度前缀与一份UTF-8 JSON frame，请求/回复各只允许一份；前缀超过父策略`B_input/B_output`时在分配对应缓冲区前拒绝，禁止无限读取、第二frame、尾随正文或用stderr填成功回复。编码固定sorted keys/紧凑分隔符/ensure_ascii=False/拒绝NaN；金额和原时间保持字符串，原金融ASCII canonical/hash配方不改。stderr是独立有界运维流，空流合法；有界私有诊断不能替代非空协议stdout，不能打印到公开报告。

在原模型构造之前检查字节、深度、成员数及calendar数量等资源预算；只拒绝，不能修剪原输入。编码也须计数和检查D，不先建立任意大JSON副本再测长度。原DB JSON取回/ORM对象水合发生在claim中，本切片不能据child配额声称父进程这一步也有硬内存上限；这是明确剩余边界。

## 正常计算、取消与发布

父的推荐顺序：

1. 原claim成功，建立D并reserve本Worker slot；核原environment、原请求引用和传输容量。不可先spawn再发现不支持或限额未定。
2. 建新自有Job及有界IPC，以suspended方式创建固定venv进程，使用原CreateProcess句柄完成归属；限额/归属成功才resume。保留原launcher/base身份及所持原句柄。
3. child在原Decimal上下文及原纯函数中解析、运行、序列化。父并行消费有界stdout/stderr，避免双管道阻塞；同时按原250ms节奏查询原run是否仍匹配。
4. 父的绝对截止执行不能依赖正在等待PG的线程；需要本owner拥有的独立截止观察者或等价可验证机制。它只作用于本次新计算Job。观察者停用后必须实际join，不能只Timer.cancel便关闭/复用其可能仍访问的Job句柄。
5. 用户取消、attempt失效或lease失效时，父永久拒绝当前输出，并结束本次自有计算Job。无需让child拥有DB或传入DB查询回调。原已登记的USER_CANCELLED/新attempt保留，`fail_attempt`的原匹配门禁拒绝更新时不得声称已登记新失败。
6. Worker正常STOP仍停止领取并无限drain；不是用户取消，不因STOP强行结束计算。该计算仍服从自己的240秒资源边界，原30秒stop观察预算不提高。
7. 成功回复只能在完整frame、正确上下文与环境、实际原exit0、Job.active=0、所有流/线程归还、原句柄关闭确认、D未到且父原取消检查仍允许时被放行。EOF、文件存在、一个exit0或业务状态failed不能替代这些事实。
8. 父构造原payload，保留原kind/data_mode/release/dataset/config/environment/revision/dataset_basis与原result，不增加资源字段。随后走原`publish`与同事务report/succeeded写入。

发布还要增加独立的父内存resource gate：调用前检查一次；在`publish`取得原run锁、完成原许可/数据集核验及payload摘要之后，紧邻第一次报告/成功状态写入之前，再检查D和本次准入归属，避免锁等待、原核验或摘要生成越过截止。它不替代原attempt/token/lease、研究许可或数据集核验，不改变金融时钟；生产execute路径不得绕过该gate。父按原报告/manifest形状和上下文准入，不重新跑一遍历史金融计算，也不以wire SHA代替金融规则正确性。

240秒是计算及发布准入截止，不是“数据库commit一定在某个单调钟瞬间前物理完成”的承诺。最后门禁通过后的原DB提交仍按原事务规则处理；提交结果未知要保留未知，不猜回滚，不重标旧run。已经确认超时/超限/取消或收尾未知的输出永不进入publish。

## Windows资源后端的最低要求

- 当前方案预期`ActiveProcessLimit=2`，对应标准venv launcher及base；正式值须由同解释器/版本的真实reference进程树确认。不是“1次计算只能开1个OS进程”，也不是允许执行任意第3方子进程。
- 整个计算Job设aggregate committed-memory硬限额，不能把它叫RSS或父进程/主机总内存限制。Job不设breakaway/UI限制；对现有外层Job或内层venv Job不兼容时拒绝，不能采用逃逸外层Job来通过。
- 内存hard cap可拒绝commit而不自动kill。普通completion消息可能丢失，不能仅凭exitcode、MemoryError或没收到消息推断“本Job确实触及/从未触及内存上限”。仅有可归属的实际限额证据才用限额分类；无证据的异常退出保留通用计算失败/未知。
- 保留原CreateProcess的hProcess/hThread至assign/resume步骤结束；不能将当前只读`NativeProcess.OpenProcess`句柄用于Assign，也不能依赖Popen返回后已经被关闭的原hThread来Resume。NativeProcess可单独观察身份及退出。
- **启动失败同样必须有归属**：suspended创建后Assign失败的进程尚未进入Job，关闭进程句柄不会结束它。允许仅对本次原CreateProcess未resume句柄执行TerminateProcess并观察原退出，完成全部句柄收尾；不能留下它后直接返回unavailable，更不能按PID终止既有进程。原子Job-list创建可另评估，不是首切片前置框架；任何做法都不得扩大为Worker/API的Kill后备。
- 正常成功只在Job空后关闭资源；超时/取消/溢出可硬结束本次新Job。Terminate、等待、IO线程及每个自有NativeClose/流关闭的调用返回分别确认；不能靠日志判断，不自动重试未知close，最初异常/中断优先。

官方约束来源待实现按同版本核对：[Job限制](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)、[嵌套Job](https://learn.microsoft.com/en-us/windows/win32/procthread/nested-jobs)、[AssignProcessToJobObject](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject)、[Job completion port](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_associate_completion_port)、[CPython 3.12 venv launcher](https://github.com/python/cpython/blob/3.12/PC/launcher.c)。这些是设计依据，不是本机已运行的证明。

## 配额先测后冻结

目前不指定内存MiB、IPC字节数或cleanup reserve。先由Root派发一次只针对新自有reference的测量，之后再冻结生产策略与验收输入：

1. 固定当前Windows/Python/venv、四个数学制品、依赖锁、原规则及已批准TEST输入。覆盖两登记算法、最小历史、正常完整/不完整结果及接近现有5000 bars/5500 sessions/1000 actions边界的合法组合；不补假成交或更改财务规则来制造规模。
2. 原件分别保存：请求与原result字节数、编码/启动/解析/计算/序列化/全部退出/IO/关闭耗时，真实进程数、Job峰值commit、各原进程身份及退出、父编码/接收阶段自身内存。不能把不同项目的独立峰值相加伪称同一时点总量。
3. 在4核8GB目标环境预算下选择有说明的余量，冻结`M_job_commit / B_input / B_output / B_diag`及有界结构参数。仍须保父进程、API、PG和OS空间；这不是参考规模或整机性能验收。
4. 用真实已配置Job分别证明内存commit拒绝、进程数界限、超时及正常结果仍可通过。可使用明确标注的自有诊断child验证OS后端，但诊断输出绝不能进入金融publish或冒称登记策略成功。

无法安全测定、落实或验证这些限额时，首切片不可宣布可用，也不能把临时测量上限悄悄当正式默认值。

## 失败词汇与0051

沿用`COMPUTE_TIME_LIMIT`。Root已选新增三个公开静态码：

| 码 | 能证明的语义 |
| --- | --- |
| `COMPUTE_RESOURCE_UNAVAILABLE` | 当前平台/后端或已测定资源策略不可用，不能安全开始计算；首切片Linux走此码 |
| `COMPUTE_RESOURCE_LIMIT` | 真实观察到本次输入/输出容量超限，或有可归属的OS限额证据；不凭普通异常猜内存超限 |
| `COMPUTE_CLEANUP_UNCONFIRMED` | 本次计算资源、IO/观察线程或句柄收尾未确认；无结果发布，slot保持未知 |

私有工程证据可用闭合子类别区分input/output/job等，不把任意异常文本、凭据、文件路径或源payload放入公开reason。已知资源拒绝不套用`FROZEN_ENVIRONMENT_UNAVAILABLE`，也不隐藏在lease过期或泛未知任务词汇里。真正环境不匹配、输入无效及普通计算失败保留原类别；资源已未知时不能继续通用自动retry/spawn。

新增正常0051迁移，只让新三个码在当前`platform_task_source_reason`映射中前向透传；保原签名及依赖身份，其他旧分支逐项不变。不得修改冻结0030/0035或回写旧任务事实、source event和历史原因。同步Python `task_source_contract`/`alert_schemas`/`alerts`及前端alerts/transition闭合集合和文案，否则真实失败会在读取层被拒绝。当前head/health/backup等注册按正常0051更新，旧0050验收继续保原范围。

Linux的新回测不得在原进程fallback：在原run/attempt门禁下记录资源不可用。现有历史报告及原权限下的读取/导出不因此失效；其它Linux Worker能力不冒称已获得资源隔离。README/TODO必须明确收窄的首切片边界。

## 最小实现文件与验收门禁

建议新增：`research/backtests/compute_contract.py`（有界wire与原manifest同配方校验）、`compute_child.py`（固定纯入口）、`platform/backtest_compute_owner.py`（slot、截止、IPC与准入）、`platform/backtest_compute_windows.py`（本次Job/原native资源）。这些是本模块专用代码，不从tests/artifacts导入生产，也不改旧控制器为通用Terminate工具。

现有最小改动：`backtests/jobs.py`的execute与publish资源门禁；`platform/tasks.py`将同一owner传入真实task；`worker.py`在正常完成发布之前确认owner空闲。owner必须由生产Worker生命周期拥有，不能每个job新建后遗忘上一个unknown。加0051原因映射、当前schema注册及上述公开解析/文案；`service.environment_manifest`、四个数学文件、原输入/报告schema和经济许可保持。

至少需要以下有限验证，再由Root安排正常新TEST链，而不是本设计阶段运行：

- 无资源反例证明现240秒尾部计算/序列化漏检；新完整截止、锁等待后的发布gate、取消与lease/token竞争，不允许迟交写报告。不能只测mock计时器成功。
- wire的超长前缀、截断/多frame、额外键、bool/int、重复键、错run/attempt/request/hash/environment/policy、金额浮点和错误诊断；有界stdout/stderr并发读取与IO线程实际归还。
- 真实自有Windows测试证明标准venv两进程、assign-before-resume、外层Job限制与嵌套行为、有效commit/进程上限、正确所有权的终止及全部exit/Close BOOL；partial setup、observer失败、主异常/中断、unknown不能二次close或再spawn。
- 原普通回测与新child产生的`report_to_dict`、金融manifest、input/report hash、最终payload/report ID逐项及原字节一致；覆盖Decimal、非ASCII身份、actions、incomplete、取消，不改原断言来迁就漂移。
- 新自有当前TEST库走真实队列/Worker、原SQL身份与许可、正常成功及真实超限后无report，原attempt/source事件/新原因读出；再证明unknown slot禁止下一计算，Worker正常停止不能发布completed。正常服务/页面失败可见性与资源原件独审单独验收。

本文件只是下一切片设计。实际资源测量、实现、正常正向/超限、未知保留及独审全部未执行；注册观察、预测、账户信号/读取重算、Linux后端、跨Worker配额和多日稳定继续留在P0/T19范围中。
