# Worker 控制入口本机记录计划

日期：2026-10-27。此文保留本独立切片设计，正常验收另见末节；设计本身不作为运行证明。既有候选文件模块的原件和结论保持各自范围；完整 P0、真实 launch 生命周期、API 控制、外部配置、口令轮换和其他敏感入口继续待办。

## 范围与原源码事实

- [`laicai.worker_control`](../backend/src/laicai/worker_control.py) 是原 CLI：`prepare --research-only|--full`、`ready --control-directory`、`stop --control-directory [--timeout-seconds]`。实际启动仍由 `laicai.worker --control-directory` 完成；prepare 只创建私有票据，ready 是原状态读取。此切片只登记 prepare／stop，help、参数拒绝和 ready 不制造操作记录。
- [`platform.worker_control.prepare`](../backend/src/laicai/platform/worker_control.py) 返回精确四键：`contract/control_directory/launch_id/launch_sha256`。它冻结模式和当前启动要求，不证明消费者启动或注册。
- 原 `stop` 首次完成分支核原 worker／launcher 身份及双 native exit0，核 STOP／result，保存 completed；已有 completed 分支重验原文件并返回相同完成结果。两者都返回精确六键：`contract/control_directory/launch_id/worker_exit_code/launcher_exit_code/result_sha256`。这个返回不能区分本次新发 STOP 与重放原完成。
- stop 原授权不依赖当前 Settings、源码或数据库；新增登记不可把当前 target／ready 检查变成停止旧实例的前提，也不增加停止调用、重试、Kill 或等待预算。

## 方案与决定

| 方案 | 实施与适配 | 风险／决定 |
| --- | --- | --- |
| 适配器复读控制目录并重走验证器 | 可获得更多私有身份和原时钟 | 额外 IO，容易调用打开进程句柄的 ready／stop，且引入原件与当前状态混淆；不采用 |
| **原成功返回的纯内存适配器** | CLI 保留原调用与输出，适配器只收已返回对象及实际 prepare 模式 | 能证明的范围较窄，但语义清楚、默认关闭无需额外来源 IO；采用 |
| 新增安全投影文件与版本协议 | 可单独保存更多投影 | 新增落盘和恢复状态，没有本切片所需收益；不采用 |

适配器只观察原入口返回，不声称独立重开控制原件或再次核验进程。不得调用 `prepare/ready/stop/_launch/_ready/_result`，不创建 engine、socket、任务或任何 native 验证句柄，也不 `resolve/stat/open` 控制路径。纯语法可检查闭合字段、固定 contract、32hex ID、64hex 私有哈希形状及控制目录末段与 ID 相同；路径和哈希随后丢弃。

## 公开闭合合同

沿用 `host-journal-started/v1`、`host-journal-finished/v1` 和 `host-journal-record/v1`；文件大小、根容量、完整根准入、最新20条、actor 和记录哈希规则保持。`COVERAGE` 的既有固定 token 保持，页面范围文字准确追加这两个 CLI，不重命名所有旧 DTO。

两动作均只接受 actor `local_program/cli`。Started 仍是独立 `operation_attempt`，before_version 为 null。成功 Finished 对象统一为：

```json
{"kind":"worker_control_launch","id":"0123456789abcdef0123456789abcdef"}
```

| 动作 | outcome | details 精确字段 |
| --- | --- | --- |
| `worker.control.prepare` | `control_prepared` | `kind:worker_control_prepared`、`research_only:严格bool` |
| `worker.control.stop` | `stop_verified` | `kind:worker_control_stopped`、`worker_exit_code:严格int且0`、`launcher_exit_code:严格int且0` |

reason 均为 `SOURCE_RESULT_OBSERVED`；before_version、after_version 均 null，source_refs 必须为空列表。不新增 SourceRef／VersionRef，不向旧 action 的 outcome、details 或绑定规则扩宽准入。prepare 的 research_only 来自本次实际传给原函数的已解析参数，表述为“准备研究队列／完整队列控制票据”，不表示真实队列已启动。stop 不补模式或 Worker UUID，因为返回值没有这些字段。

无已确认成功返回时仅沿用泛 `unconfirmed/SOURCE_OUTCOME_UNCONFIRMED`，object／after_version／details 均 null、source_refs 空；不从路径末段、部分文件或异常类型补出对象、reject 原因或回滚结论。journal_status 的 recorded 只说明该观察记录已确认保存，与业务 outcome 分开。

## nonce 与信息边界

launch／STOP 含 nonce；ready 引用 launch SHA，result 引用 launch／ready／STOP SHA，completed 引用 result SHA。因此五类私有文件及上述传递哈希全部不进入公开记录，也不拿原 CLI 返回整体做公开摘要。不得公开控制目录、PID／ticks／image、数据库名、目标指纹、口令、任意异常文本或私有原件内容。原 CLI stdout 仍保留其原协议供本机操作者使用，不把它复制进页面 DTO。

记录自己的 id／started_sha256 只从已白名单化的 journal 数据计算，不包含这些私有控制哈希。observer 的 occurred_at／recorded_at 是登记器实际观察与记录钟；原返回没有 stop 时钟，不生成“实际停止时间”。stop 页面用“原入口完成结果已核验”，并明确可能是原完成重放；不写“本次新发停止”“本次首次停止”或“当前仍运行”。

## CLI 与适配器接线

拟新纯 API：`worker_result(action, result, *, research_only=None) -> 六个 Finished kwargs`。prepare 要求严格 bool，stop 要求 None；只验证原四／六键和固定 contract，丢弃 path／全部 private hash。返回原对象 ID、专属 outcome、固定 reason、null after_version、空 source_refs 和专属 details。

CLI 保留 safe logging → 原参数解析 → 原业务调用一次 → 原 JSON 序列化／stdout／退出分支。只有 prepare／stop 在原 Discard 范围内 best-effort begin；调用返回且原序列化成功后 finish_from。ready 不引入 journal，也不触发适配器。登记关闭不调用 builder，不读取控制原件或派生额外运行上下文。

异常路径保原 NotReady=3、参数拒绝=2、通用失败=1、原 BaseException 传播及主异常对象；只 best-effort 保存泛 unknown。辅助 begin／finish／notice 的异常不替换原结果，也不额外执行业务调用。Registration 存局部值，离开 Discard 后按原 `host-journal-registration/v1` 静态 stderr 协议发 notice，保 stdout 原字节。stdout 发送失败不倒改已观察的业务结果；journal 不是 stdout 送达证明。

本切片不修改 `platform.worker_control`、`platform.local_control`、Worker 扫描／排空／锁／队列／clock，也不把现有 CLEANUP 常量扩成独立关闭证明。本切片验收时 `NativeProcess.close()` 未检查 CloseHandle 返回 BOOL；后续[关闭修复](acceptance-native-process-close-20261027.md)另行验收，本记录不追认本轮内部关闭证明。

## 验证与有限正常链

1. 合同：两成功分支、action/object/outcome/details 交叉拒绝、严格 bool/int、32hex、null versions／空 refs、泛 unknown 全空；旧记录原字节重放及全部旧 action 规则保持。
2. 纯适配器：原4／6键精确验证、私有字段仅形状检查且不公开；修改 nonce 派生私有 hash 后，安全投影本身不变；拒多键、错 contract、ID／目录末段错配及 bool 假0。禁 socket／Popen／native／路径 IO，确保不是隐式调用控制验证器。
3. CLI：prepare／stop 原业务各一次，模式参数绑定、ready/help/参数错无新增登记；保原 stdout／静态 stderr／退出及主异常。disabled、损坏 root、builder／finish／notice 失败不反转业务；重复 stop 仍仅观察相同原完成结果。
4. 正常验收由 Root 另行派发：新独占当前 TEST 库与受控 research-only idle Worker，原 prepare、实际独立 launch／ready、正常 stop、再 stop 原完成重放；原60秒扫描与无限业务 drain保持，CLI原30秒观察上界不增加，不 Kill、不收养外部进程。原票据及原进程 native/Popen／BOOL、完整PG目录和正常操作本身的允许差量分别核，不能要求正常 Worker 本身完全不产生运维变化，也不能给审计放开宽表白名单。
5. 普通 API 同页四宽只读取实际根，展示 prepare／stop 与重放观察，实际 body、固定 build、全根原件和正常 API／PG 停止各自确认。新记录不向业务 PG 增加审计 DML；与原 Worker 业务变化分开说明。

验收通过后仅勾本切片。真实 Worker 启动／生命周期记录、API 控制、外部配置、真正口令轮换、正式采集／注册、restore-preview 以及基础运行事件保持原 P0 后续范围。

## 当前验收

[正常链路有限验收](acceptance-worker-control-journal-20261027.md)已通过：新当前0050空TEST库，两代research-only实际prepare／launch／ready／stop与第一代stop复核；5控制观察加1配置观察，正常API及四宽8图，17原命令双0、9份完整PG捕获和资源正常停止已独审。

ready发生在Worker并发运行中，没有独立静止前后PG目录；仅按源码／CLI回归及最终6条记录证明无新增journal，不把它写成ready-only零DML实测。业务临时NativeProcess的后续关闭修复另行验收；原定义反例及独审器失败保持，各自修复不改原正常case或扩大金融／多日结论。
