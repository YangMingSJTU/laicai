# 独立公开只读发布桥的运行与回退

本方案将发布桥与原本机监控后台分开：桥只读取受控本机API已经保存的监控结果，不连接数据库、不请求腾讯、不创建规则、不启动采集器。后台保持唯一五分钟采集。2026-12-07 首次桥接未改变原采集任务与source；2026-12-08 的本机静态资产修订另经受控流程批准新source、deployment、采集任务及新桥绑定，保留同一专用数据库、原事实和采集节奏。Funnel目标的变更由单独、精确绑定原配置的部署脚本执行，本Task工具不操作Funnel或Pages。

用户已授权所有访客同份公开数据、不增加登录。来源用途仍按[独立核验](tencent-public-display-review-20261207.md)记录为未取得第三方转授权，不将这份工程接线计划称为数据方授权。

## 当前部署绑定

2026-12-08 当前桥根为 `C:/Users/40144/AppData/Local/LaicaiMonitorPublicBridges/3e55771809fa4ccaa26ccdd3c19cbbc4`，binding SHA-256 为 `29e3e1e66d9689873f117219b65ac1b0ce9c58dff70320b1db1a38771bdccd70`，任务为 `LaicaiMonitorPublicBridge_3e55771809fa4ccaa26ccdd3c19cbbc4`。它批准的上游仍是监控根 `96b19e2b12a8405d8343b17081e07a40`，deployment 为 `a25e670e60a8404aa3574518b5673fc7`（SHA-256 `cec77d06f3f07c8f387a7dca5be018499fd340d6a56703b4cfe1982b4797b02d`），source 为 `1091c07f1a183aafd4efc443d519a2a4df575d562b40ee1334cbd87b31bcc3b6`。

本机8062使用 `D:/GitHub/laicai/.local/monitor-stage-a-20261208-6f2c1a71e0ca4d0c8e6bb66f5229571c/normal-candidate-2`。Funnel仍转发8064，本轮仅正常停止旧桥、精确移除旧任务，随后以全新桥根批准新上游绑定，没有修改Funnel映射。原profile、bootstrap、凭据、同六字段数据库身份及历史保留；原source journal前缀不变，新激活仍遵守300秒冷却。

首次 `47da050db8194c48886476c4bb8dbc59/d82681de663d4036b007b2ef5454c826` 未完成的结果保留。独立续接原件位于 `.local/monitor-static-production-continuation-20261208/09ba9582afe340589d9a2f8f59fa5641/eb7704d913a54f3099e71a1b22bf93c2/`；本机结果为 `local_cutover_verified_external_https_pending`，父Popen与两个Native实际退出0并关闭句柄。原失败没有被后续成功重标。本轮冷启动的完整DTO与上游身份准入不等于来源成功；暖机时source_id可为空，不据此声称盘中新鲜行情或实际买卖候选通过。当前入口与只读Task查看命令见[部署说明](public-monitor-deployment.md#当前后台入口)。

原冷却后的02:00自然检查及随后新后台公网四宽验证已另行通过，原件在 `artifacts/public-monitor-stage-a-after-cutover-20261208-a25e670e/`。本机四宽及草稿读取也已通过；当前closed空价／0规则／0提醒的范围见[第一批验收](acceptance-monitor-stage-a-20261208.md)，不修改上述原续接结果。

## 不可变桥与任务绑定

桥由 `scripts/public_monitor_bridge.py` 管理。正式私有根目录位于 `%LOCALAPPDATA%/LaicaiMonitorPublicBridges/<32hex>`，TEST使用独立的 `LaicaiMonitorPublicBridgeTests`。桥配置绑定脚本、依赖、当前用户SID及原批准的上游root、deployment、source和端口；上游每次读取都要核对受控运行票据、实际原生身份、监听归属和完整运行时身份。只有同一批准root/deployment/source的新合法API代可以重新准入，不依赖固定不变的api_instance，也不能接管碰巧占用端口的其他服务。

任务工具为 `scripts/monitor-public-bridge-task.ps1`，命令只有 `prepare/install/status/remove`。任务名 `LaicaiMonitorPublicBridge_<root32>`；Task原件只写入该桥自己的 `task/`，包括不可变binding、expected.xml、注册返回及独立重读XML、原安装意图、确认和每次删除原件。任务安装不写running意图、不调用Task.Run、不启动来源。

Task action使用固定Python与脚本绝对路径，参数为 `-I -B <public_monitor_bridge.py> run --root <原私有根>`。当前用户InteractiveToken、LeastPrivilege、Logon以及按原binding创建时刻确定的TimeTrigger共同生效；每分钟无限重复、IgnoreNew、PT0S、AllowHardTerminate=false、StartWhenAvailable=true，不使用RestartOnFailure。自然重复发生时，已有桥运行则不重复启动；durable desired为stopped或缺失时，run仅返回，不创建bridge run或读取上游。

## 首次桥接激活流程

以下保留首次8060→8064的接入流程。当前Funnel已经指向8064；后续桥重绑定沿用该端口，不重复切换原映射。

1. 完成纯边界测试和新owned TEST：过去StartBoundary自然初启；仅故障注入TEST桥原进程，下一自然周期恢复；正常合作停止后，再经过一个自然周期，Scheduler LastRunTime前进且终态0，但没有新bridge run、active或业务端口；最后原Task精确移除。来源请求应始终为0，不把闭合TEST响应称为真实行情成功。
2. Root显式准备全新正式桥配置，保存当前原上游事实、桥脚本／依赖摘要、桥配置摘要、原Funnel独占路由原件。不得复用失败root或修改旧配置来伪装新批准。
3. `prepare/install/status`后单独显式执行桥的 `resume --root <原根>`，等待自然TimeTrigger启动；核原bridge server／launcher、原ready、固定桥端口所有权、精确上游准入、完整公开DTO及所有禁用写路径。桥ready不自动证明行情新鲜或曾发生候选。
4. 先在本机8064完成原生身份、监听归属、闭合DTO、精确CORS及只读禁用路径验收；再由Root使用独立冻结脚本精确把原Funnel目标从8060改为8064，随后立即采集实际公网HTTPS正文、CORS和禁止路径原件并与本机对应。公网复核失败时保留该次失败原件，只有当前mapping仍精确属于本次变更时才恢复原8060目标。HTTPS通过后再发布前端并完成实际Pages四宽。保留原8060应用和原采集后台；不停止或迁移采集器，不新增临时公网端口或路径。

## 正常停止与回退

桥的停止权来自原私有launch、ready、STOP、result和实际原生身份，不依赖当前脚本摘要、上游可用性或数据库健康。仅调用该桥原 `stop --root <原根>`，等待已接请求排空，保存原server／launcher实际退出、句柄关闭和端口释放；超时或未知不能自动Kill或重试未知关闭。

若需要临时将公网降级到原8060空态读取入口，须先核该应用仍由原受控后台持有，并由Root独立脚本核当前Funnel仍是预期8064转发，再精确改回8060；如果已出现foreign配置则保留未知，不覆盖。这只是公开入口降级，不是本机界面、采集Task、源码或数据库版本回退，不能代替下面的静态资产修订流程。

桥desiredStopped、原active已清、原端口释放、Task整体XML匹配且隐藏实例0后，才能执行Task `remove`。删除过程持该桥自己的StoreLease，重新核对XML与无活动状态，删除后再次核任务不存在及隐藏实例0，lease释放和helper退出均确认后才记录完成。不得删除未知marker、递归删除私有目录、数据库或来源证据。

## 静态资产版本的正常回退

旧静态目录 `D:/GitHub/laicai/.local/monitor-state-ui-build-20261203-e6b23660/normal` 和旧deployment `71bebbfbf05c420088fff1bca511b18c` 保留为历史证据。需要恢复旧界面时，以当前 `a25e670e60a8404aa3574518b5673fc7` 及其精确seal为前驱，创建另一个明确的 `monitor-deployment/v2`、`kind=static-assets` 修订，目标选原封存旧静态目录；继续使用当前批准source。不要重新启用旧71任务或将原profile改写为旧版本。

1. 在当前受控版本仍运行时，使用 `scripts/prepare_monitor_static_revision.py capture`，显式提供原root、`--predecessor`和`--predecessor-sha`；保存原运行票据、七个原Native、Task整体XML、同六字段数据库身份、完整规则／事件／命令及行情不可变前缀、来源journal前缀。前驱身份或原结果不明则保留未知。
2. 用原票据正常停止当前监督进程与业务代，确认原七个Native实际退出0、句柄关闭、端口释放及原completed；只读等待Task空闲且隐藏实例0后，单次精确移除对应watchdog。桥也按自己的原票据正常停止和精确退役，不能按端口猜进程。
3. 使用同一helper的 `prepare`，绑定原review ID／SHA及目标 `--static-dir`，创建全新不可变修订。保持同root、DB、relay、cadence、端口与凭据；保留原profile、bootstrap和所有旧修订。以新的独立批准修订安装watchdog，初始desiredStopped，再显式resume并等自然周期启动。准备与新准入使用新解释器，不能以父进程缓存旧模块冒充当前代码。
4. 核新原生身份、Task实例与监听归属、新静态index／资源实际字节、数据库完整事实、非监控表与序列、来源journal原前缀及300秒冷却。随后以全新私有桥根明确绑定该新deployment／source，正常安装、resume并核完整DTO。桥仍监听8064，Funnel映射可保持不动；另做实际HTTPS及Pages四宽核验。

该流程是正常的新静态修订，不恢复或迁移数据库，不覆盖已封存静态目录，不增加采集器。若需要回退backend代码，须另行批准与验证源码／依赖兼容；不能把上述界面回退当作源码自动回退。任何原STOP、删除或启动结果未知均保留原件，后续独立清理或续接不能改标旧结果。

每个原失败或未知结果保持原状态，后续成功和单独合作清理写新记录。Scheduler自然周期终态码、Task工具原Popen／Native退出、桥原服务退出、浏览器与HTTPS证据分别记录；不把Task.LastTaskResult代替没有采集到的短命进程原生退出，也不把有限TEST、手动Run或自然一分钟恢复称为实际Windows登录／系统重启、多日稳定或第三方数据授权。
