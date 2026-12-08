# efinance 本机五分钟监控

2026-11-26 用户选择先接本机真实行情，公网页面另行核实。本模块只用于本机价格观察与候选提示，不授予研究、模拟、订单或公开展示用途；旧日常服务及旧数据保留。

2026-12-07 用户已改为腾讯本机主源，efinance 保留显式可选。当前腾讯盘中新鲜报价和正常页面读取已接通；下文 SDK 准备流程仅用于可选 efinance，不是当前生产来源。两者保持同一五分钟采集与公开隔离边界，不自动回退，见[当前记录](acceptance-tencent-main-monitor-20261207.md)与[腾讯准备步骤](monitor-background-runtime.md)。

## 接入范围

首批固定两只已明确市场身份的证券：`1.600519` → `STOCK:SH.600519`、`1.510300` → `ETF:SH.510300`。它们是连接验证的初始范围，不是投资推荐，也不等于已同步用户自选。当前中继版本不自动发现证券或扫描全市场。

使用 `efinance==0.5.9`，在独立 Python 3.12 环境安装；未安装到 backend venv。SDK 的 `get_latest_quote(..., quote_id_mode=True)` 每批只选择上述代码，避免代码搜索。源码及版本依据见 [固定 SDK 源码](https://github.com/Micro-sheep/efinance/tree/c8fd370a3109b2d14a121e3a32a86e9c8354b01b)、[PyPI 0.5.9](https://pypi.org/project/efinance/0.5.9/)。GitHub latest release 的旧标签与 PyPI 版本分开记录。

SDK 选择原请求 URL、参数及头；独立采集器替换网络传输层以限制 HTTPS、明确代理、超时、重定向与响应大小。SDK 自身的任意诊断不进入产品日志。`f2`／`f18` 从实际 JSON 正文以 Decimal 读取，不使用 DataFrame 浮点作为价格事实；`f124` epoch 直接转 UTC，`f297` 与中国时区日期核对，不把本机接收时钟当行情时钟。

## 状态与周期

只有原本机监控采集器每 300 秒调用一次中继。中继没有独立轮询器、行情缓存或定时器；额外 GET 不会绕过 300 秒最小尝试间隔。网页仍每 60 秒读取保存状态，页面刷新不访问来源。

SDK 默认字段没有权威停牌／交易状态。中继的 `market_status` 只是保守的报价监控准入：来源同日、来源时钟新鲜且处于已核标准连续竞价窗口时才可进入 `trading`；集合竞价、午间和不确定窗口不产生当前提示。明确的标准非交易时段可保存 `closed`，保留原时钟且不显示为当前有效机会。没有用本机星期伪造实际交易日历，也不宣称已证明个股可交易。盘中真实效果仍须交易时段另验。

未取得响应、字段不完整、未来／过旧时钟、重复／缺少证券均使整批不可用；无零价或 DEMO 补位。上游明确拒绝时暂停等待处理；429 至少等待五分钟，并尊重更长的 Retry-After 后同源重试，不换 IP、代理、请求头或来源绕过。原有五分钟快照窗口和 180 秒提示有效期不延长。

2026-12-03 新增网络／数据／时钟／拒绝／限流闭合诊断，原四份不可变采证之外另有私有 `summary.json`，持续记录真实尝试和最后成功时钟。页面刷新不续写这些时钟。当前 efinance 原请求和官网公开请求格式仍在 HTTP 响应前断开，未取得报价；腾讯候选的本机单次快照已实测，但不能据此切换既有选择或公开展示。见[恢复与候选核验](acceptance-monitor-recovery-20261203.md)。

## 独立后台

新 profile/v2 在私有目录中固定中继脚本、SDK 环境完整文件清单、解释器、显式证券与代理。未提供代理时明确不使用环境／Windows 注册表代理；可选代理只能是配置中精确的无凭据回环地址，不自动切换。

监督进程持有中继的原始 native 身份与票据。停止先排空 HTTP／采集器，再通过原 STOP 正常关闭中继，确认原退出和端口释放，最后 smart stop PostgreSQL。`ready` 仅证明进程及监听就绪，不证明已取得行情。

公网应用的数据库和来源设置继续为 None，Funnel 仍只转发公开端口，不转发本机应用或中继。

## 准备命令

环境安装原件和固定依赖保存在本轮独立 source probe；下面命令只封存已安装环境，不安装 SDK、不访问行情、不启动进程。

```powershell
& backend/.venv/Scripts/python.exe scripts/prepare_efinance_monitor_relay.py `
  --run --python D:/absolute/isolated-sdk/venv/Scripts/python.exe
```

使用它实际返回的 `relay-config.json` 准备全新专用数据库／profile，不覆盖旧 profile：

```powershell
& backend/.venv/Scripts/python.exe scripts/prepare_monitor_runtime_store.py `
  --run --static-dir D:/absolute/normal-build `
  --relay-config C:/absolute/private-source/relay-config.json
```

TEST 验收加 `--test`，不与旧库共用；`--exercise` 仍只用于原无中继 TEST 流程。任务安装和合作停止见[后台说明](monitor-background-runtime.md)。新源码或 SDK 改变后，旧启动封存不自动更新；移除已正常停止的原任务或禁用已确认孤立的旧任务可用原 profile XML 核验，不能据此启动过期代码。

新 `--provider efinance|tencent` 是显式选择，生成 `monitor-local-quote-relay-config/v2`；不传仍为原 efinance v1。腾讯只需独立 Python 3.12 标准环境（可用 `python -m venv --without-pip <新目录>`），无需安装 efinance。两种配置均完整封存独立解释器、环境、脚本及固定证券，不自动切换或兜底。
