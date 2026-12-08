# 策略总览正常服务有限验收

## 结论与范围

2026-10-21，新自有0040 TEST库通过正常 `scripts/start-backend.ps1 -Port 8046` → `laicai.server` → `laicai.main:app` → 实际 `frontend/dist` 四宽页面联验。原始进程运行结果为1项通过／98.50秒，内含4个实际浏览器项目通过／61.37秒，无重试或跳过。这次不是公共DTO重放；此前[重放验收](acceptance-strategy-overview-20261021.md)仍保留原范围。

本轮只增加验收脚手架和文档，没有生产代码、依赖或迁移变化。结构仍为 `0040_stock_daily_display`，62表／91项保护／13序列。日常0033及已加载API、Worker不切换；不证明持续Worker、交易窗口、多日稳定、完整STR-01或T19，不开放真实模拟或数据权限。

## 实际链路

准备阶段通过正常业务writer生成8个历史发布版本，包含同草稿v1/v2、两算法、样本不足、暂停／停止／归档。另以实际UTC创建未发布编辑草稿及仅现金TEST账户；精确v1账户计数为1，其他版本为0，无订单、成交或确认任务。历史准备时钟退出后才启动API；API使用真实UTC，旧心跳诚实显示迟延／受阻，不伪装当前在线。

API关闭六项运行开关和独立分红query开关，不启动Worker或外采。静态页面直接由同一8046服务提供，所有允许请求均 `route.continue`；禁止外网、写方法、WebSocket及Service Worker，没有 `route.fulfill`、代请求或浏览器时钟补丁。

四宽为1440×900、1024×768、390×844、305×844。每个项目验证：

- 默认real总览为空，明确fixture范围才显示TEST版本；编辑器原有全草稿目录不冒充按总览scope过滤。
- 搜索、分类、工具、算法、意图、核验状态、归档和排序，完整配置原地展开，链接打开原v1而非最新v2。
- 返回后修改但不提交草稿；筛选、刷新和故障恢复始终保留同一输入DOM及内容，并阻止脏草稿跳转。
- 四个ready后父进程精确停止原API并确认端口空闲；页面真实刷新失败，撤下当前状态及账户数，保留带原时点的静态行。
- 四个offline后正常重启同一owned库，API实例ID改变，schema／source／target相同；手动刷新恢复，不重载页面或丢输入。

每项目记录83个GET、67份原始API响应及1次计划内总览断线失败；无写请求、未知拒绝或pageerror。独立保存raw base64、SHA256及解析正文，父流程逐份核对；每份HTTP证据758,200字节。浏览器实际下载5种资产并核对构建字节，不声称全部10个lazy资源均已加载。外围候选行情的空态／不可用响应不算行情接入成功。

## 数据、视觉及退出

准备结束先关闭任务连接并确认无其他写者，再封全库指纹；最终停止API、等待浏览器Job后再次核验。前后完整逻辑数据、结构／保护／序列的指纹文件字节一致，SHA256均为 `71b26a0e9210fb8307b56c8b1a79fa40abc28bdf445a8ca70bf69f83d086baf3`。正常API启动源指纹为 `f6ef459aba880246e8158e44e3a2f0cab4bd57a28d25e2a8d41468d00d2febd1`；10个相关生产源文件也与前轮冻结值一致。

16张normal／details／offline／recovered截图已逐张查看，无横向溢出；1440及390首屏前三项核心指标通过实际命中／遮挡检查，305按自然下滚。细节长标识可换行，TEST范围和断线提示清楚。精确句柄Kill只证明退出，不称优雅关闭。

本轮成功库 `laicai_test_process_210b572bf3ea47ebbc12ed1241b25f6c`／OID1153320已由原租约按所有权正常清理。[独立复核](../artifacts/strategy-overview-service-independent-review-20261021.md)在04:15:32–33Z确认三轮库名／OID／会话均为0，八个原API PID、8046监听和相关Node／Chromium候选均缺席；同时重算原始响应、16图及64个原工件，未改原证据。日常API／Worker、前端及PostgreSQL原进程身份保持，不据此声称日常业务指纹不变。

## 失败记录与回归

首轮68.07秒失败：隐藏行情初始化的两项精确不可用context读取被测试白名单误拒；同时合法空stdout被非空协议读取规则误拒，导致确认API已停止后仍保库。仅修测试白名单与专用日志读取，不放宽公共协议reader。原回执保持unconfirmed；确认name／OID1150379／owner／COMMENT及零会话后，于04:02:51Z非FORCE清理该自建库，原日志另存postdiagnostic。

第二轮102.59秒失败：父流程读取已发布ready控制文件时出现一次Windows EACCES，未进入停机屏障，浏览器随后等待stopped超时。API退出、日志封存及全库不变已确认，库OID1151850正常清理。仅对自有控制文件的Windows访问／共享冲突增加最多2秒重试，仍受原绝对期限限制；持续拒绝、坏JSON、错nonce／hash仍失败，不改ACL或安全设置。

两个失败运行与红回归均保留，不重标成功。最终离线59项通过、1项资源测试在IO前跳过；FE默认加载26条无IO边界断言，实际4项跳过。Ruff／格式、严格E2E类型及生产构建通过。仍有既有Starlette弃用提示和主包960.90kB的体积警告，不声称性能目标达标。

## 复验入口与证据

从仓库根运行 `backend/tests/test_strategy_overview_service_live_pg.py`。默认不连接资源；实际运行须同时设置 `LAICAI_STRATEGY_OVERVIEW_LIVE=1`、`LAICAI_E2E_DATABASE_ISOLATED=1` 和私密 `LAICAI_STRATEGY_OVERVIEW_LIVE_TEST_ADMIN_URL`。该URL仅接受本机15432／laicai／逻辑占位库 `laicai_test_strategy_overview_live_admin`，不得含PG或query覆盖；占位库不连接，每次新建随机TEST库。先构建前端、确认8046空闲，不能接管端口占用者。95秒项目、120秒浏览器总预算及未知清理保库规则保持不变，见[方案](strategy-overview-service-plan-20261021.md)。

- [成功原始回执](../artifacts/strategy-overview-service-20261021T040940Z-91070480afe041b9a1e12feb998173c4/receipt.json)、[浏览器原始结果](../artifacts/strategy-overview-service-20261021T040940Z-91070480afe041b9a1e12feb998173c4/results.json)、[真实运行JUnit](../artifacts/strategy-overview-service-live-run3-20261021.xml)。
- [最终离线JUnit](../artifacts/strategy-overview-service-offline-final-20261021.xml)、[空日志红回归](../artifacts/strategy-overview-service-empty-log-red-20261021.xml)、[控制读取红回归](../artifacts/strategy-overview-service-control-read-red-20261021.xml)。
- [首轮原回执](../artifacts/strategy-overview-service-20261021T035859Z-7149206db839471eb6347ac6b647bba8/receipt.json)、[第二轮原回执](../artifacts/strategy-overview-service-20261021T040442Z-ce5179e7e8c74b998cd0b8a4d9cd6bef/receipt.json)。
