# API监测自然投递有限方案

状态：有限单元通过。第二轮新自有0039库的正常API、自然第二轮投递、四宽真实页面、正常关闭与独立资源／停止证据复核完成；首轮失败保留，见[验收](acceptance-api-monitor-natural-delivery-20261021.md)。不计完整T18／T19或日常切换。

## 目标与取舍

证明正常API后台会在浏览器不参与时收取新来源，而不止证明直接调用consumer有效。当前`main`真实lifespan启用monitor后首轮立即执行，后续每轮完成后等待60秒；不是严格每60秒起跑。

| 路径 | 成本与适用范围 | 选择 |
| --- | --- | --- |
| 新自有TEST库＋有限正常API子进程 | 多验证真实HTTP、进程与退出边界，可接真实同页读取 | 采用，复用所有权与安全日志原则，不泛化旧只读入口 |
| 同进程ASGI＋正常lifespan | 实现较小，可证明后台线程自然提交 | 不能同时证明冷HTTP／独立进程及浏览器实际读取，可保留作单测 |

不修改E或股票查询的GET-only预览：它们替换了lifespan、关闭monitor，原验收范围保持不变。无生产迁移或金融算法变更。

## 正常周期证据

新建当前0039随机自有TEST库，关闭四种外采、开启monitor，不运行Worker。专用固定loopback端口8044必须预先空闲且始终绑定自有子进程；占用则失败，不收养或停止占用者。API使用正常`main` lifespan与安全服务器配置，不替换`run_monitor`、周期、consumer或runtime状态机。

先用真实HTTP确认首轮提交。随后父流程使用正常`research_jobs.create_run`创建实际UTC的TEST backfill；空provider注册表产生明确blocked，无网络、队列或金融写入。记录实际调用时段、SQL捕获时点及事务提交确认，均须晚于首轮确认。

等待自然后续周期：精确source的v1原子delivery、对应incident／event与公开limit20响应必须出现，发生在source捕获及提交确认之后、300秒观察预算内。禁止手调consume、publish、runtime.finish或改sleep。旧回执、首轮前来源、旧last_commit、busy／失败周期不能充当新送达证明。此结果只覆盖这个TEST来源与有限时段，不推广所有家族或持续SLA。

首次实际尝试已失败并保留原记录：第二轮真实投递存在，但验收把墙钟间隔当成精确60秒，实测59.990115秒而拒绝。本机Python3.12的monotonic为GetTickCount64，分辨率15.625ms；[CPython实现](https://github.com/python/cpython/blob/3.12/Lib/asyncio/base_events.py)按单调时钟精度调度就绪回调。据此只在验收周期下限固定允许两tick（31.25ms）量化，不开放参数、不改变正常sleep60、观察预算或任何来源／提交／回执顺序。超界仍拒绝，实际间隔单独记录；不把此量化当作业务SLA。首次自有库／OID及API／8044已独立确认清理，未运行浏览器，不改标通过。

## 页面与隔离

当前history是固定水位，不自动轮询。验证自然HTTP可读后首次展开／显式刷新同页历史，核对精确原source、原因和来源／平台时点；不能声称已展开历史会无操作自动换水位。顶部监测状态的60秒GET与后台60秒周期分别表达。

页面选中明确的TEST范围：运行提醒面板读取真实本机HTTP，外围行情仍是标识清楚的DEMO，不宣称整页真实市场联通。本次请求使用正常limit20，但记录少于20，不代替真实20条边界分页验收。

正常GET不创建来源或回执；后台只允许该任务、journal与明确平台投递／历史数据变化，金融、报告、市场事实和队列保持。身份、marker、来源指纹、观察上下文或端口不匹配立即失败。所有DSN与环境值仅私下传入，工件不保存凭据。

新有限进程边界必须可请求正常服务器退出，等待真实lifespan取消和executor线程drain。旧OwnedWorker最终terminate，不能直接证明正常停止。选择本次owned目录固定STOP文件的异步watcher：严核路径／无链接、初始不存在、小字节、manifest摘要／nonce／PID，只设置自有server.should_exit；相比stdin控制，不新增Windows管道读取线程。真实serve返回后核lifespan无失败、runtime stopped，写一次性shutdown checkpoint，父再核退出码、端口和会话；请求退出不等于确认退出。

观察300秒外单独预留STOP正常等待20秒和紧急回收5秒；退出、会话或提交不明时保库，不强制断连。紧急terminate即使回收成功也不升级为正常退出。本次不人为保持inflight生产者：真实lifespan返回及stopped证明正常关闭，不能反推STOP当时必为空闲；专门drain行为仍依赖对应纯回归，不扩大实际结论。离线先验六类负例：旧周期冒充、监测失败／busy、GET写入、错身份／端口、未知提交、退出未确认。实际结果和独立资源核对另写。

## 专用入口与工件

仅新增`backend/tests/current_api_monitor_*`有限工具及对应测试、独立Playwright配置，不增加生产路由或数据库结构。测试子应用额外诊断只返回封存身份摘要，不发起SQL或外采；正常业务路由与lifespan不替换。API私有manifest封存库身份、当前完整catalog、构建资源摘要及一次性停止锚。STOP必须绑定该manifest、API实例和PID；shutdown checkpoint记录真实服务器返回、lifespan状态及stopped监测上下文。

浏览器使用另一份无凭据manifest，只含构建摘要、实际公开来源／incident／monitor证据。固定Node／配置由白名单环境启动，不继承数据库、代理或任意Node注入变量；只有四项目实际退出成功、HTTP证明与截图齐全、全部自有派生进程已确认退出才记通过。未选择浏览器步骤就明确标记未运行，不能用后端成功替代页面验收。

缺少显式测试开关时默认跳过或拒绝，不读取被忽略的私有工件。离线回归、实际API投递、浏览器与资源清理分别记录结果；全局采样可因没有Worker而显示来源不可用，精确目标的已提交投递不等于整个系统健康。
