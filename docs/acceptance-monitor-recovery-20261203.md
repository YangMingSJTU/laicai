# 监控恢复与本机行情候选核验（2026-12-03）

本轮针对后台离线、efinance 无响应和错误提示笼统三个问题。五分钟采集、每六十秒读取已保存状态的节奏不变；不新增产品登录、付费服务、实盘交易或公开行情权限。

## 发现与修复

旧监控 profile `3efe56fb7f624309a5f563abc210b7b8` 的原运行 `72f6de2574e0455f8490a39fa8f9b665` 已没有原进程，但仍有 active／running.lock，缺少 STOP、result、completed。原 PostgreSQL 日志记录 11 月 29 日异常关闭；12 月 2 日开机后的任务返回 3。原运行结果保持 unknown，不以今日的新实例补证。

新增 `monitor_runtime diagnose/status`，只读检查原控制、原生进程身份和本地监听，不解密凭据、不连数据库、不请求行情。进程完整快照才能证明 PID 不存在；权限不足保持未确认。运行中也只代表进程状态，来源状态明确为 `not_checked`。

新增任务 `retire`，仅在旧 XML／SID／安装原件、原运行身份、全部原进程消失、全部四端口空闲和任务无实例均核验后，禁用旧任务。只允许 Enabled 的变化，保留旧库、锁与全部故障记录；不停止进程、不删除或改用旧数据库，也不把旧运行标为正常停止。

来源错误现在贯通中继、后端保存状态与页面。网络、无效正文、异常时间、过旧、拒绝访问与限流有独立的闭合代码；未知或任意异常文本仍不显示。错误正文限 16 KiB，成功正文仍限 128 KiB，原三秒本机读取预算保持。中继遵守原五分钟间隔；429 至少等待五分钟并尊重 Retry-After，明确拒绝访问暂停等待处理，不更换身份或自动切源。

中继保留原四份不可变采证，另写私有最新运维摘要，记录实际尝试次数、原始成功／失败时钟及闭合诊断，不含报价、代理或任意异常文本。页面仅对核验有效的全休市批次显示“当前为非交易时段”；休市报价仍不作为当前价格显示。“刷新监控”明确只重读保存状态。

## 来源结论

efinance 仍为已选本机来源。当前隔离 SDK 0.5.9 与官方主分支对应实现未变；原 SDK 请求与官网公开请求格式分别作一次有界直连测试，均在 HTTP 响应前断开，没有真实报价。未使用 Cookie、指纹、代理池或非官方网关绕过。

腾讯为独立、显式选择的候选，默认配置仍为原 efinance v1；新 v2 要求固定 provider，不自动轮换。腾讯适配器使用标准库、固定两只标的、GB18030 严格解析和原始十进制字符串，按同一保守时段策略核验原行情时间，不推断交易日历。

单次腾讯 HTTPS 探针收到真实 HTTP 200、完整 1096 字节正文及两只标的：贵州茅台 `1485.00`／前收 `1481.78`，沪深300ETF华泰柏瑞 `4.129`／前收 `4.151`。原行情时间分别为上海 16:14:33／16:14:37，属于收盘后快照，不能称为盘中实时行情或买卖点触发证明。原件 `.local/tencent-local-availability-20261203/02759b8af6554bdfb30a0e531a368481/`；实际正文的离线重放逐字段通过。

## 独立测试与原件

- 中继 125 项通过，包含显式实际正文重放；后台控制 136 项通过；任务脚本最终 27 项通过。
- 后端七个明确的 intraday 测试文件 155 项通过、17 项 PG 条件跳过；另有七个内存边界探针。跳过及内存探针不称为实际 PG 或墙钟证明。
- 前端相关 49 项通过，TypeScript、lint、格式和脚本检查通过。普通构建位于 `.local/monitor-state-ui-build-20261203-e6b23660/normal`，没有覆盖旧资产或发布到 Pages。
- 新腾讯 TEST 根目录 `C:/Users/40144/AppData/Local/LaicaiMonitorTests/b776b566d75043158c36159e28ef44d3`，使用独立新库与原生运行控制；首次真实报价已保存。四宽只读浏览器核验为 closed，原件 `artifacts/local-source-closed-ui-20261203-b776b566/`，64 份实际正文，未注入响应或发起写入／直接来源请求。
- 首次退休旧任务的命令被拒绝：测试中继仍占用 8063，四端口空闲条件不成立。此拒绝不放宽、不重标；等独立测试正常停止后另作原件核验。

## 本轮实际运行结果

腾讯 TEST 原运行 `02c03ee3294c445795450a40c8f58586` 两次实际 HTTP 200、完整正文均通过接入；自然开始间隔 **301.368320 秒**。79 张表的两次完整 RR／只读快照仅 `intraday_runtime` 改变，15 个序列不变；两条收盘事实保持第一次接收时间，第二次读取没有续写报价。规则、提示、命令为空，不证明真实候选触发。

第二轮后由原 STOP 正常停止，外层 runner 与 stop 父进程均实际退出 0，五个原生进程完成与端口释放见原 `completed.json`。TEST 数据目录保留供复核，进程已停止，没有删除或把它接成生产库。原件为 TEST 根下 `local-source-acceptance.json`、`first/second-snapshot*.json`、`public-monitor.body` 和原 run／relay 的原始正文、启动／ready／STOP／result／completed。外层 runner 代码另存 `.local/local-source-acceptance-20261203/5d98d92bcc8c42268eae96a7247d937e/run.py`，未改写前次 runner。

TEST 正常停止后，旧任务退休操作 `dab5aa5148624923b588022029e9dee0` 成功：只禁用 `LaicaiMonitor_3efe56fb7f624309a5f563abc210b7b8`，前后 XML、准入与确认保存在旧根 `task-retire-dab5….*`。active／running.lock／原 unknown 保留，未写旧 completed、未连接旧库。

生产仍按用户已选 **efinance** 恢复，未自动采用腾讯：

- 新独立库／profile：`C:/Users/40144/AppData/Local/LaicaiMonitor/1ccd97f639274604a77e19ee65735b17`，迁移头仍 0051。
- 任务：`LaicaiMonitor_1ccd97f639274604a77e19ee65735b17`；实际安装／Task.Run 命令退出 0。
- 当前原运行：`49fe9cb485c0443f8daf851883730f00`。原生诊断为 running，本机实际 GET 为 unavailable／`INTRADAY_SOURCE_UNAVAILABLE`，无报价；真实 SDK 来源问题仍未解决。
- 本机四宽只读失败页面通过，原件 `artifacts/monitor-recovered-efinance-ui-20261203-1ccd97f6/`。正常构建实际资产与闭合错误提示核验，未注入响应。
- 实际 Funnel HTTPS 为 200 空态，来源／数据库仍关闭，CORS 只允许 Pages origin；公开 allowlist 的 POST 返回 405，私有账户／规则路径返回 404。原件 `.local/monitor-recovery-live-20261203/f6ca77c0e22c4ed4b85335b7007a3576/`。

第一份恢复 HTTP 检查 `d8a9a599154d419b8ca30141d31957d6` 的 runner 错将非公开规则路径预期为 405，断言失败；失败响应状态／正文未收集，先前已收正文保持。另次修正按公开 allowlist 检查通过，未重标首份失败。初始化脚本一次加 `-I` 因同级工具导入不可见而在模块导入阶段退出，未进入创建逻辑；正常脚本入口另次准备成功。

这是有限本机收盘快照、诊断与恢复验收，不证明腾讯盘中新鲜度、实际买卖候选、重连恢复、自动异常恢复、多日稳定或公开展示许可。当前任务独立于 Codex，但实际重新登录仍待另验。公网应用继续不连接数据库或行情来源；Pages／main 未推送，日常／研究数据库和旧未知结果保持。

## 本次来源核对依据

核对 [efinance 固定源码](https://github.com/Micro-sheep/efinance/tree/c8fd370a3109b2d14a121e3a32a86e9c8354b01b)、[PyPI 0.5.9](https://pypi.org/project/efinance/0.5.9/)、[东方财富行情中心](https://quote.eastmoney.com/center/gridlist.html)及其实际 HTML／JS。原件见 `.local/efinance-official-web-review-20261203/8897d892014c4a90b81faa1d50480f53/`，SDK 与官网格式各一次网络尝试分别保存于 `.local/efinance-current-probe-20261203/aa4fdef356d9463ba56561cbc4fbb7b3/` 和 `.local/efinance-web-compatibility-probe-20261203/983c07efb6d249d1b36cc17e604ff521/`。社区关于网关、Cookie 或 IP 的建议不作为官方兼容依据。
