# API / Worker 受控日志有限验收

日期：2026-10-19。结果：本单元工程验收通过；T20 与完整产品计划仍未完成。

## 交付范围

按[日志合同](safe-operational-logging.md)采用统一入口、闭合日志和纯 ASGI 异常边界：

- 新增 `platform/safe_logging.py`、`platform/http_safety.py` 和 `laicai.server`；API/Worker 在运行依赖导入前安装安全日志，Windows、Docker CMD、CI 及常规进程烟测同步 API 入口。
- 日志只含固定事件、级别、UTC 时间，HTTP 可附服务器随机 ID、有限方法和状态。第三方 msg/args/extra/异常及原始路径、query、header、body 不进入输出；覆盖独立 logger 和 logging `lastResort`。
- 受控业务响应保持；框架默认422改为静态无输入回显，意外500为静态且 no-store；响应开始后只中断，不追加第二次响应。取消不伪装成功，lifespan 失败和失败清理保持失败。
- Worker 原 guard、队列、扫描顺序、所有权和健康检查 UUID 结果保留；仅修复已终止取消 Future 的忙循环，外部取消仍等真实在飞线程结束后释放所有权。

没有新增依赖、修改锁文件、迁移、冻结金融源码、环境绑定或原业务数据。没有启动监听 API、常驻 Worker、前端、容器或公网部署；本轮不作真实数据库或持续处理验收。

## 实际验证

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| 全后端非 integration | 7,188 passed，1,212 integration deselected，45.24s | [最终 JUnit](../artifacts/safe-logging-backend-final-20261019.xml) |
| 六模块安全专项 | 176 passed，15.56s | [专项 JUnit](../artifacts/safe-logging-focused-final-20261019.xml) |
| Ruff | `ruff check backend` 通过 | 当前代码本机检查 |
| 格式 | 本轮 Python 文件 `ruff format --check` 通过 | 当前代码本机检查 |
| 差异 | `git diff --check` 通过 | 无提交或推送 |

专项测试已包含在全量内，不相加宣称不同测试数量。两个现有 FastAPI/Starlette 测试接口弃用警告保留，未为清警告改锁文件或金融环境。没有 UI 代码变更，本轮未重跑浏览器或新增截图；上一模块证据仍以其原日期和范围为准。

复验：

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests -m "not integration" -q --tb=short
```

## 对抗与真实框架组合

使用明确假秘密哨兵，不使用真实凭据。实际 handler 输出验证 CRLF、连接串形状、任意 extra、异常链/ExceptionGroup、会抛错的 str/repr 和日志目的地失败；不是只检查 caplog 中的事件名。

测试实际已安装的 Uvicorn Config、h11 RequestResponseCycle、Starlette 和 LifespanOn，使用内存 transport、不绑定 socket。覆盖成功、框架验证、依赖/响应模型错误、部分响应、background 失败、取消、启动/关闭失败及未取回 asyncio Task 异常。SIGINT 路径只模拟收到信号状态并拦截 raise_signal，没有向系统发送信号。

Windows 28 项入口检查为静态/语法及全拦截 PowerShell mock：Start/Stop/HTTP/监听器检查均替换，不启动或停止实际进程。检查精确模块和解释器、父子 PID/创建时间、超时仅回收自己启动的合法子进程；旧 Uvicorn、伪模块和不匹配所有权均拒绝。

## 发现并修复的问题

1. Uvicorn 禁用 access propagation 后 ERROR 仍能经 Python 默认 lastResort 原文输出；实际配置后先复现旧 fallback 泄漏，再验证安全 fallback 闭合。
2. Uvicorn shutdown 用失败标志而非 raise；后来 SIGINT 重抛 KeyboardInterrupt 又可能掩盖该失败。真实无监听关闭链已验证失败非零，不能报告正常停止。
3. asyncio 安全 handler 原来装在 startup 太晚，现提前到 serve、运行配置装载之前；诊断 hook 自身失败也不再触发 Python 原始异常兜底。
4. 无响应返回和本地坏 header 构造必须区分未发送/已发送，避免裸 plain500 或错误判定成功。
5. 测试 fixture 恢复 logger.level 时未清启用缓存；改用 setLevel，实际 before/during/after 回归通过。
6. Worker 将 terminal CancelledError 当外部待收尾取消反复 shield。已补五项回归：两类终止 Future、完成/取消竞态、实际 executor producer 取消及 Event 阻塞线程多次外部取消后的真实 drain。私有 Future 不向业务暴露；不将任意第三方强行 cancel Future 等同 OS 线程终止。

全量首轮有一条旧监测生命周期测试仍要求原始 ValueError，见[首轮报告](../artifacts/safe-logging-backend-all-20261019.xml)。已按新静态 LifespanFailedError 合同更新，仍严格检查失败不得服务、原 engine 必须 dispose；未删除资源释放断言。最终全量全绿。

## 当前运行与剩余边界

本轮只读监听器检查仍仅见原 PostgreSQL `127.0.0.1:15432`、PID 35352；8000/8037/5173 无常驻监听。原库本轮未连接、升级或重标；8037 独立预览副本及适配入口仍待确认，不用测试或改配置绕过原数据库/环境门禁。

这不是持久安全审计：没有 security 表、提交水位、投递回执、登录/TLS、口令轮换或实际备份恢复证明。普通403/422、来源受限与混合错误不自动当作攻击/确定篡改/授权撤回。独立 migration/collection/dataset CLI、历史专项 factory、直接 print/子进程输出和将来自装 handler 仍是单独范围；现有凭据遗留项没有因本单元而关闭。
