# efinance 本机接入有限验收

日期：2026-11-26，Asia/Shanghai。用户授权方案一：先验证本机真实行情和五分钟监控，公网展示另行核实。当前不能声称真实行情已接通；已完成的工程与未取得的真实输入分开记录。

## 原实例与边界

开始前只读核对旧监控 profile `C:/Users/40144/AppData/Local/LaicaiMonitor/c6a8b7e0cb564352a113e93a9c830438`，原 host 21540／PG 21448 的出生值及镜像匹配，两个原生句柄均关闭确认，8062／8060／15434 仍归原进程。三个实际 HTTP 200 与原 profile seal 已保存：`.local/efinance-current-state-20261126/23cd1d9b1c834b7894a668bad8f33ec8/before.json`。

本轮不升级或修改旧日常／研究／模拟数据库。公网应用始终 database/source=None，Funnel 不转发本机应用或 SDK 中继。SDK 接入只用于本机显示与候选监控，不改研究、金融或来源公开发布权限。

## SDK 与真实网络观察

独立环境：`.local/efinance-source-probe-20261126/4d8ca48c515e4ffa996b0fb8c2a38efb/venv`，Python 3.12.14，`efinance==0.5.9`，24 项依赖有固定安装报告与冻结清单，backend venv 未增加 SDK。wheel SHA256 为 `787b4068eac2d0757a39c8f6f652067892586af24fa3795eb15268fac20a8b11`。三个核心源码文件与 GitHub main `c8fd370a3109b2d14a121e3a32a86e9c8354b01b` 实际字节一致，GitHub latest release 的旧 v0.5.5 标签不冒充安装版本。

每次只请求同一批 `1.600519`／`1.510300`，使用原 SDK 请求选择，不做全市场扫描、代码搜索、代理轮换、请求头伪造或其它来源回退。

| 独立观察 | 实际结果与原件 |
| --- | --- |
| 12:25:14 UTC，SDK requests 直连 | `ConnectionError`；无 HTTP status、headers、body；probe 与父退出 1。原件在上面的 `4d8ca...` root。 |
| 12:27:19 UTC，显式既有回环代理 | 先确认原 HTTPS_PROXY 为无凭据 `http://127.0.0.1:7890`；`ProxyError`，同样无 HTTP 响应，两个退出 1。原件：`.local/efinance-source-probe-20261126/6181df6a6a44408f81edc1337eee66a3/`。 |
| 12:38:03 UTC，生产拟用 bounded urllib 传输层独立诊断 | 同 SDK／原 URL／参数／头／证券、显式原代理，单次 `RemoteDisconnected`；无 HTTP 响应，两个退出 1。原件：`.local/efinance-source-probe-20261126/b40329dfca644f3ca6823b36d6cc8018/`。 |

以上均在上海晚间盘后，不是交易时段实测。未取得报价或来源时钟，不推定具体封禁／限流／TLS 原因，也不把失败改写为已连接。所有请求保留证书校验和禁重定向，不因连接失败改 IP、关闭 TLS 或绕过访问拒绝。

## 工程验证

- 新独立中继的 68 项专项通过：精确小数／原时钟／缺失与异常正文、严格采证目录、四次采证上限、单批 300 秒限频、明确拒绝后锁定、分块读取原预算、原 STOP／排空／关闭失败保留未知。
- 隔离真实 SDK 的离线完整字段适配退出 0；`offline-sdk-result.json` 明确 `real_network:false`，只证明 SDK 至适配器协议，不证明真实行情。
- 前端修复真实重复事实导致的更早固定截止边界：旧后端 pure projector 的合法 overdue DTO 被旧 parser 拒绝，最小修复后正反回归及相关 35 项通过，原断言／期限未改。复现原件：`.local/real-monitor-readonly-review-359df19e/`。
- 新普通构建：`.local/monitor-real-readonly-build-20261126-e5bea938/normal`，原封存构建与已发布 Pages 资产未覆盖。
- 任务脚本 15 项通过；只允许已停原任务的 remove 使用原 profile XML，启动仍核当前源码／SDK／静态资源封存，不获得运行旧代码的权限。

独立环境首次全量封存原件：`C:/Users/40144/AppData/Local/LaicaiMonitorSources/b8e4fe850f6a448ca6b2bae75363b08f/`，4568 文件／99,329,792 字节，manifest SHA256 `0307bf96f9a9a13d949fd7be7db4b977d894e83ca725d81801f323eb1049d281`。第一次实现重复扫描祖先路径导致准备偏慢，准备本身已完成；后续优化须保持完整文件 admission，不通过扩大原启动期限掩盖。

## 后续实际链

### 新 TEST 原生与 Task 链

实际 TEST root：`C:/Users/40144/AppData/Local/LaicaiMonitorTests/a6a4994baad14c1a93bc564a74990839`。新 profile/v2、SDK 环境及普通构建按实际字节准入，初始化 PG 正常停止后才启动原生监督进程。

第一代 run `8212a6d0eb5d4608b8300080fa50dd17`，两次实际上游尝试相隔 **303.873392 秒**。这是原 300 秒等待加处理／启动开销，不承诺精确整点。两次均为 `RemoteDisconnected`，没有 HTTP status／headers／body；API 状态两次保存为 unavailable，未写报价／规则／提示。`efinance-acceptance.json` 明确 `control_passed_source_unavailable`、`real_data_received:false`，顶层原执行退出 0；不把它称为真实行情通过。

原 v2 STOP／result／completed 核对 host、host launcher、PostgreSQL、relay server、relay launcher 五类原退出均为 0，句柄关闭与端口释放确认。原件和顶层日志：`artifacts/efinance-natural-test-20261126.log`。

随后同一 TEST profile 实际安装 Task／Task.Run，第二代 run `32e5052295264239bd7bb2be95593476`。只读核本机 unavailable、公开 unconfigured；第二份完整 79 表／15 序列快照与第一代首轮相比仅 `intraday_runtime` 改变，全部序列保持。该第二代也由原票据正常停止、五类原退出 0，任务精确 XML 核对后移除；命令原件在 `artifacts/efinance-task-test-*-20261126.log`，私有 root 下的 `task-restart-observation.json` 和完整快照保持原件。

### 四宽失败页面

正常 TEST API 的 1440／1024／390／320 四宽实际 body／headers／hash 和截图通过，原件：`artifacts/local-monitor-failure-ui-20261126-2ba1b000/`。正式本机的独立四宽结果：`artifacts/local-monitor-production-failure-ui-20261126-8dceb2db/`。每份均为 64 份实际正文、8 次 monitor GET、11 个不同静态文件与封存构建字节匹配；父 Node 真实退出 0、浏览器正常关闭，截图已视觉复核。

两份验收都严格使用 `local-monitor-unavailable-browser/v1`／`collection_failure_no_data`：无 source ID、成功采集时间、当前价格或提示；下轮时间只是计划。没有 route fixture、直接中继 GET、watchlist 或规则写操作。它们不证明真实报价或候选。

### 当前正式后台

当前 profile：`C:/Users/40144/AppData/Local/LaicaiMonitor/3efe56fb7f624309a5f563abc210b7b8`，专用数据库 `laicai_monitor_20261126`，当前 run `72f6de2574e0455f8490a39fa8f9b665`。Task `LaicaiMonitor_3efe56fb7f624309a5f563abc210b7b8` 已实际注册并 Task.Run；含隐藏枚举的唯一 Running 实例 GUID 为 `{9F9DCE48-395A-41AD-81BF-AC5A9F99E980}`。

`deployment-observation.json` 保存六份实际 HTTP 正文／响应头／哈希：本机 health 数据库 ready、runtime、monitor unavailable；public monitor unconfigured，public accounts 与 relay 路径均 404。SDK 只在独立隔离子进程中运行，没有改 backend venv。公网没有数据库、来源或数据，Funnel 原 443→8060 保持；`.local/efinance-release-20261126/` 保存实际外网 HTTPS 空态及原响应头／body，Pages 资产与 main 本轮未推送。

替换前原监控五表均为零，完整 79 表／15 序列快照另存旧 profile 的 `efinance-cutover-before-database.json`。旧 run `b8d0faa9454041feb8b04a3fc4d4c39e` 按原 v1 票据正常停止，host／launcher／PG 原退出 0；旧任务只在正常停机、原 profile XML 精确匹配后移除。旧数据目录原件保留，未升级／迁移原数据库；其它日常／研究服务未动。

192 项后端／中继／任务脚本联合回归通过，Ruff 与 diff 检查通过。独立 SDK 全目录准入优化后，原 4568 文件 manifest 完全相等，有限实测 catalog 1.3379 秒／完整准入 1.2392 秒；旧慢探针约 70／72 秒原样保留。修复按已核文件大小读取而非逐小文件预分配 64MiB，保持完整目录／单链接／文件前-opened-后身份／上限及链接拒绝，不增加原 30 秒启动期限。这是本机有限测量，不是冷磁盘 SLA。

最后有限独审确认 current profile／SDK seals、五类当前原生身份／259 状态、四监听归属、Task GUID／XML、两个 TEST 原始退出收据和完整数据库差量。私有 root 的 `audit-progress-bb192a2f48664091be2d7aa562ba1b37.json`、`audit-final-bb192a2f48664091be2d7aa562ba1b37.json` 与独立 supplement 分别保留；第一次保存正文检查误用字段名而局部 unconfirmed，按实际 `quote_status` 的补件通过，不改写首次结果。历史退出依据原 completed 收据，未重新持有已退出的历史句柄；独审未重新查询旧 TEST 任务注册表。

**最终范围仍是工程接入、失败监控和控制链通过；真实报价尚未取得。** 盘中真实价格穿越、真实交易时段、实际重新登录／Windows 重启、多日稳定和公开展示用途均继续待验。不能把 SDK 安装、离线 fixture、reader ready 或失败重试改称真实行情成功。

配置与保守范围见[本机接入说明](efinance-local-monitor.md)。
