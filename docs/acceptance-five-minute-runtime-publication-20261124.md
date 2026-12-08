# 五分钟后台与公网更新有限验收

日期：2026-11-24。工程时间策略与自然周期见[五分钟验收](acceptance-five-minute-monitor-20261124.md)，真实来源缺口见[来源复核](five-minute-source-review-20261124.md)。本轮只创建新的监控专用数据库，不升级、重启或切换旧日常服务；公开应用未配置数据库或行情源，不发布 TEST 数据。

## 当前可访问结果

- 公网：[GitHub Pages 来财](https://yangmingsjtu.github.io/laicai/)，无需登录，只读。
- 本机：[专用监控应用](http://127.0.0.1:8062/)，普通构建与专用新数据库；真实源未配置。
- 新 profile：`C:/Users/40144/AppData/Local/LaicaiMonitor/c6a8b7e0cb564352a113e93a9c830438`。
- 登录任务：`LaicaiMonitor_c6a8b7e0cb564352a113e93a9c830438`，当前用户最低权限、InteractiveToken、隐藏、无执行时限、禁止硬终止、重复实例忽略。已实际注册并手动运行，独立于 Codex 执行会话。
- 原始 run：`b8d0faa9454041feb8b04a3fc4d4c39e`；原 host PID 21540、venv launcher PID 36572、PostgreSQL PID 21448，身份由原票据绑定，不以这些 PID 授予未来停止权限。

独立只读 TaskScheduler 实例观察使用含隐藏任务的 `GetRunningTasks(1)`，唯一同名实例 GUID 与原 Run confirmation 的 `{DF26FF36-6563-4A51-862F-52B714A770C0}` 一致，EnginePID 36572 与原 launcher 一致。`GetInstances(0)` 对本次隐藏任务返回零，原观察另存，不把零当作无运行实例；State4 和上述含隐藏枚举分别记录。

实际 Windows 重启、重新登录、注销后运行、休眠唤醒及多日稳定尚未验证。任务注册与手动 Task.Run 不等于上述结果；操作见[后台说明](monitor-background-runtime.md)。

## 原生进程、任务与持久保存

最终自有 TEST root：`C:/Users/40144/AppData/Local/LaicaiMonitorTests/0e65e71289194a9c9972d4d445ef9fdf`。

1. 新 initdb 与迁移正常退出，0051 实际 SQL 核对数据库名／OID／所有者／所有者 OID／marker／system identifier、实际 data directory／服务地址／端口；凭据由当前用户 DPAPI 保护。
2. `control-acceptance.json` 两代实际原生进程与 PostgreSQL 启停通过，顶层执行退出 0。两代保留同一规则，第二代完整数据库指纹保持，15 个序列不变。初始非空规则为正常库级 TEST ingest/create，HTTP POST 只是同原键回执重放，不称浏览器或初始 HTTP 创建。
3. 实际 TaskScheduler 注册、Task.Run、两份正常 HTTP 200、原票据 cooperative stop、任务 LastTaskResult=0、任务移除及 GET 缺失确认通过。此第三代 run 为 `dfb8f8905a74479bbc5d1a2c03d4f7d3`，`completed.json` 记录原 host／launcher／PostgreSQL 均退出 0、句柄关闭确认。正文见 `task-local.body`／`task-public.body` 和原响应头；public 为空，local 保留 TEST 规则。
4. 命令原件为 `artifacts/five-minute-runtime-test-fourth.log` 与 `artifacts/five-minute-task-test-second-*.log`；私有 root 下保存 XML、各次 unknown intent、独立 confirmation 与正常控制票据。

新正式 profile 准备后先正常停止初始化 PostgreSQL，再安装任务，待旧 reader 退出后运行。`http-confirmation-7f976bdab39445cda929505659ec7be2/observation.json` 保存五份实际 HTTP 正文／响应头／哈希：本机 `/api/v1/health` 数据库 ready、runtime、v2 monitor，以及 public health／v2 monitor。两 monitor 均为 300 秒策略与真实 unconfigured 空态。

同一监督进程承载本机与公开两套独立应用，不提供 OS 进程级隔离。本机应用启用监控入口，来源为 None；公开应用数据库与来源设置均为 None，不继承个人配置。启动封存、实际身份和后台运行并不证明真实行情采集、交易提示或研究 Worker 在线。

## 旧 reader 停止

旧执行会话 76323 的 reader 在 Ctrl+C 前，已持有原 host PID 25672／出生值 `134399223678854548` 及其 venv launcher PID 32180 的原生句柄，核对原记录和 8060 独占监听。独立证据：`.local/five-minute-release-20261124/9371d4d0d3d5439e99bb31fa0bbda963/result.json`，两原生退出 0、8060 释放、CloseHandle 确认。

PTY 外层返回 1 与原生退出结果分别记录，不把 PTY 退出码称为 API 原生码。更早两次未收集原生退出的旧停止保持原 unknown，不由本轮补件改标。

## Pages 与实际 HTTPS

新静态发布：`.local/public-pages/df37d51dae7743eb9100e82271740f24/publication.json`，`gh-pages` commit `10eee83197ef92dab68141a903db508776a7f582`。原发布回执为 `pages_configured_deployment_pending`；独立 GitHub GET 已确认 built 同提交与 HTTPS/source 配置，实际 body／headers 原件：`.local/five-minute-release-20261124/e2a5787bbe4240ab962614caf18a1b7f/pages-reconciliation.json`。不改写原回执状态。

独立公网 TLS：`.local/five-minute-release-20261124/f53c2eea1b964dbd8d9d3a3a4c706dd7/http-proof.json`。Google DoH 实收正文确认公网 A；curl 绕过代理并指定 `103.84.155.217`，正常证书校验。health 200、v2 monitor 200、POST 405、私有 accounts 404，保存实际正文／响应头／哈希，精确 Pages CORS、no-store、nosniff，无 Cookie／凭据许可。

正常浏览器：`artifacts/public-pages-browser-v2-20261124-4519c039/browser/proof.json`，1440／390 两宽实际打开、重载与主动刷新，收集 20 份实际 HTTPS 正文、6 次 v2 monitor；空态及五分钟说明、发布 HTML／JS／CSS／配置字节匹配。父 Node 实际退出 0 单独保存在 `node-exit.json`，浏览器关闭已确认，截图已视觉复核。此处为 `normal_browser_transport_observed`，实际 peer 为 `127.0.0.1:7890`、标为 local proxy；不能借另一份指定公网 IP 的 curl 证据称为浏览器直连该公网地址。最终重开校验见 `reopen-audit.json`。

只发布静态产物，没有暂存或上传本机后端、数据库、配置与未跟踪工作区。当前本地 HEAD 和远端 main 保持 `cfcf94ce6581a79f50f1b6c4fc272f66c67ebe2e`。原 Tailscale Funnel 转发保持 443 → 127.0.0.1:8060，没有重置其它转发。

## 修复、失败原件与限制

后台专项 68 项、任务脚本专项 14 项联合 82 通过；Pages 工具 41 项、公开无数据库正常 TCP 20 请求、相关静态检查通过。实际注册需精确接受 Windows 省略已知默认值及当前用户 SAM 名规范化，继续拒绝其它账户、额外配置、排队／未知状态和遗留 active／lock；首份 intent 使用 CreateNew。

前两轮新 TEST root `e598b10638a047579cfa1e0dfaea322f`、`8ff7bec729694c3bb0e3429e2e631665` 初始化结果仍为 unconfirmed，原 PostgreSQL 均已正常停止。分别修复 Windows initdb 的 `log_file_mode` 准入和 `inet_server_addr()::text` 带 `/32` 的 SQL 地址核验，后者改为 `host(inet_server_addr())`；不逆称原 SQL 行已采集。

第三轮 root `6f013a745e764d879ae91598a08ffb9d` 的双代 native 链 passed 并独审，后续首次任务注册后因 Windows XML 规范化校验失败，原安装 intent 保持 unknown、任务未 Run。独立核对原 XML／SID／停止的 TEST profile 后移除，另存 cleanup confirmation；首次清理探针的 PowerShell 参数错误在变更前失败，原日志保留。源码变化使旧 prepared 正式 profile `fe7707dc0df04bf7b8b23e47ce98e467` 不再满足当前 seal，未启动或改写，最终另建当前 profile。

正式部署首次 HTTP 探针误请求本机 `/health` 收到实际 404，保留原 `deployment-http-observation.json`；正确 `/api/v1/health` 的独立补件另存，不改标原结果。所有这些失败或未知结果与后续通过分别保留。

最后独审已报告 TEST 三代链、当前 Task GUID／原生身份／监听、实际 RR／只读数据库身份和空五表、公网四份正文核对无当前阻塞；但统一审查脚本在旧 reader 的 `held.json` 字段配对处停止，没有生成最终统一 audit 文件，该配对保持未完成。现有各段原件与当前就绪确认分别有效，不将此独审称为完整统一验收通过，也不因此改写旧停止的原生／PTY 分离结果。

本轮没有真实交易时段／真实价格或候选、关闭网页后的外部推送、备份恢复、故障自动恢复、未登录服务或多日证据。当前产品页面可访问，工程后台已独立运行；真实行情与相应用途仍是下一项实质缺口。
