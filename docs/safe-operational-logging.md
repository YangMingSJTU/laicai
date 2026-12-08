# API 与 Worker 受控运行日志

## 范围与取舍

本单元封闭当前 API/Worker 的标准 Python logging 输出和意外错误，不建设第二套金融环境，不写数据库。它是运行诊断，不是不可变安全审计，也不证明服务已经持续运行。

| 方案 | 可行性 | 实施成本 | 现有合同 | 架构适配 | 风险 |
| --- | --- | --- | --- | --- | --- |
| 只关 access log | 高 | 低 | 不改业务 | 局部 | 仍有启动、异常和队列泄漏 |
| 统一入口＋闭合日志＋ASGI 边界 | 高 | 中 | 保留受控业务响应 | 集中于平台层 | 需验证第三方日志兜底 |
| 逐个修改全部调用方 | 中 | 高 | 波及冻结金融源码 | 分散 | 漏点多、金融环境可能变化 |

采用第二项。代价是第三方错误不再保留自由文本或堆栈；具体业务原因继续从已有受控诊断接口核对，不能为了排错重新开启原始日志。

## 唯一日常入口

仓库根目录执行：

```powershell
uv run --project backend python -m laicai.server --host 127.0.0.1 --port 8000
uv run --project backend python -m laicai.worker --research-only
```

Windows start/stop 脚本、容器 CMD 和常规 CI 使用同一个 API 模块。默认只监听本机；容器显式 `--host 0.0.0.0`，Compose 仍只发布宿主 loopback。启动不迁移数据库，不恢复 Worker，不开放真实模拟；配置依旧只从私密环境变量继承。

不要以 `uvicorn laicai.main:app`、reload、TRACE 或自行增加 handler 替代入口。历史专项 factory/浏览器夹具不是日常入口，本轮没有启动或重新验收这些服务。

## 日志合同

每行 JSON 只包含 UTC `time`、有限 `level`、固定 `event`；HTTP 事件可附服务端随机 32 位十六进制 `request_id`、有限 `method` 和整数 `status`。不接受客户端关联 ID，不输出真实路由、路径、查询、IP、header、body、SQL、连接串、任务参数、任意 extra 或异常对象。

`emit_event` 用内部标记产生元数据。其他库的记录只成为 `process_diagnostic` 加级别；不调用 `getMessage()`、异常 `str/repr` 或堆栈 formatter。配置覆盖已有独立 handler/filter、标准 logging 的 `lastResort` 以及未捕获异常/asyncio 诊断出口；重复配置不会叠加。日志写入失败不启用原始 stderr 兜底。

`http_completed` 只代表本次响应完整发送，不证明后台健康或业务成功。普通 403/422、数据门槛和未知错误都不是自动判定的攻击、篡改或权限撤回。日志无持久提交、水位或投递回执保证，不能冒充 security 台账或 monitor/task 事件。

## HTTP 与进程失败

- 已有受控 HTTPException 和模块自己的 4xx/422 保持原 status、body、业务 header；只增加服务器 `X-Request-ID`。
- 框架默认参数验证改为静态 `REQUEST_VALIDATION_FAILED`、422、`no-store`，不回显输入；原来读取错误数组的外部调用方需适配。
- 未开始响应的意外异常返回静态 `INTERNAL_SERVER_ERROR`、500、`no-store` 和关联 ID。
- 已开始响应后失败只记 `http_aborted` 并关闭协议，不追加第二个响应或伪造完成；已经发出的 200 无法追改为 500。取消继续传播。
- lifespan 失败消息保持静态且仍失败；API/Worker 的参数、导入、配置、运行和清理异常不输出原堆栈。Worker 的已知拒绝码保持有限集合；`--enqueue-check` 的固定前缀加随机 UUID 是命令结果，不是在线证明。

## 验证与尚未覆盖

三个正式CLI随后按[局部方案](formal-cli-safety-plan-20261022.md)另行[验收](acceptance-formal-cli-safety-20261022.md)：迁移保业务直调，公告保四态原repr／exit0，数据集在事务／清理确认后才输出ID；CLI安装sink后才加载依赖，运行段直接Python输出丢弃而不存储，清理失败及未知结果不冒充成功。仅这三个命令在此范围，业务导入不安装logger。220新项含于16860非集成通过，1413未选中；fresh9是准入，不是真实迁移／采集／登记。

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_safe_logging.py backend/tests/test_safe_server.py backend/tests/test_http_safety.py backend/tests/test_safe_logging_integration.py backend/tests/test_worker_safety.py backend/tests/test_safe_server_entrypoints.py -q
```

测试使用实际 formatter、Uvicorn 配置/h11/lifespan 和 mock 进程编排，无监听 API、常驻 Worker 或业务库。专项结果与全量回归见[验收记录](acceptance-safe-logging-20261019.md)。

上述三个正式CLI之外的独立脚本、历史专项夹具、任意OS输出／子进程或库以后自行安装的handler不在新增保证范围内。默认未认证本机服务不能暴露公网。持久安全审计、登录/TLS、原凭据轮换、真实备份恢复和日常持续运行仍分别待验，不因日志脱敏而视为密钥已经失效。
