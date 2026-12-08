# 2026-10-25 本机0046运行增量

## 当前运行与范围

2026-10-25 22:31北京时间（14:31 UTC），同一10-25新建自用库从0045正常升级至`0046_forward_simulation`，并启动API8000同源构建页面和research-only Worker。打开[市场](http://127.0.0.1:8000/?page=market)或[模拟盘](http://127.0.0.1:8000/?page=simulation)即可查看；5173未启。原0033保留库、旧实验事实及其历史验收不改标。

这次切换使用已完成的[v8有限验收](acceptance-forward-simulation-v8-20261025.md)，没有开放真实金融批准、full金融Worker或公网部署。原自然TEST链700／800份成交不复制进自用库，当前模拟账户仍为空。

## 停止、备份与迁移

独立v2启动器14:30:27.939027—14:31:08.727107 UTC完成，原父runner退出0；[原status](../.local/current-20261025-71267d8631e04352bff09962033d3ae5/forward-v8-runtime-f91c5f554ed4415daa993b44bdc3e246/status.json)为`active`。旧API／Worker依原私有票据合作停止，原launcher与实际进程的已持有native句柄各退出0，监测、扫描及连接池收尾分别确认，未用Kill。

写者停止后保存3,213,878字节的PG custom私有备份，SHA-256为`4791102400bb62ee14b39fb99d844cef6f33bb315bac5307083379c0c34d57cf`。`pg_restore --list`通过只代表`toc_only`，`restore_tested=false`，不是恢复演练。正常迁移CLI及native退出0；六项数据库身份相同，69表／106保护／13序列保持。停止、备份后及迁移后逐表正文hash中，仅`alembic_version`变化。

原193条ETF价格修订、股票v3／v2资料及原计划保留；旧30项页面资产归档，已核31项构建资产随后切入。此次页面读取不是新采集。[停止后原件独立审计](../artifacts/forward-v8-activation-originals-audit-67c145defaf84062bd259c8d86cf70c2.json)重开12条原命令、7份检查点与5份快照。

## 新实例与页面核验

| 项目 | 本次值 |
| --- | --- |
| PostgreSQL | 原独立15433；同一自用库 |
| API | 8000；`e8bd381d-86fe-4286-bf9a-6d1d31018ff5` |
| Worker | `2668410c-0ba9-465b-b18c-9ed75dae705d`；`research_only=true`；platform／research |
| 源码 | `f81d4d544fdd96df021020b2cd2000d2fc04cbc53c5fcf0f5e7e5057d1722c08` |
| 页面 | 31项已核构建文件；8000同源提供 |

14:34:26—14:34:27 UTC的[独立只读HTTP回执](../artifacts/forward-v8-current-http-ce4231c3feb24f82899292f403a37b4b/receipt.json)通过，原runner退出0。实际重开37份正文共2,326,632字节：6份正常API、1份HTML、30份资产，全部200；31文件资产map逐项相符。runtime核对0046／当前源码／新API实例；股票合同仍为profile v3、daily v1与独立cash-evidence v1。readiness实际为`status=blocked`、`simulation_enabled=false`、`formal_data_ready=false`，没有提交账户或金融写入。

主线程在新本机浏览器页查看市场与模拟盘。股票保留10-23价格1335、查询2026Q2的EPS TTM 65.142936元／股、平均ROE比率0.179543（17.9543%）；股票TTM股息率仍待核。模拟盘提供新实验配置入口，但当前无账户、真实条件阻断。[市场截图](../artifacts/forward-v8-current-market-20261025.png)及[模拟盘截图](../artifacts/forward-v8-current-simulation-20261025.png)只记录该次实际视口，不称四宽或成交后UI验收。

## 保留结果与后续

首次切换`160ca5b4…`因`pg_dump-version`审计标签含下划线，在preflight拒绝；旧服务未停、库未迁移，原结果保持unknown。新v2仅规范版本探测标签为连字符，保持原工具路径、严格格式、身份／备份／停止与期限；原已封源helper未改。首次HTTP审计`ba6cfedf…`已收到6份实际正文，但验收器错误检查不存在的`can_create_account`字段，原unknown保持；新的HTTP审计按实际readiness字段独立通过。

本次不证明备份实际恢复、自然下次采集、跨日／多日稳定、真实formal发行与到期、股票年度实施／支付／TTM或真实模拟。下一模块是T20恢复后的只读预览，完整T15／T16／T18／T19／T20仍按各自证据推进。
