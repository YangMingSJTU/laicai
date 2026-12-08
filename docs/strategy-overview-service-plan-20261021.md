# 策略总览正常服务联验方案

## 目标与选择

让已发布策略总览通过正常 API 监听入口读取实际 PostgreSQL，并验证断线撤回和重启恢复。沿用现有0040产品代码、正常启动脚本和真实构建，不新增预览工厂、业务接口、迁移或数据权限。

| 方案                           | 可行性             | 实现效率               | 当前约束             | 架构适配                 | 风险                     |
| ------------------------------ | ------------------ | ---------------------- | -------------------- | ------------------------ | ------------------------ |
| 正常启动脚本与精确进程句柄     | 现有入口已实际验证 | 复用握手和停止模式     | 不接管端口占用者     | 正常server与main生命周期 | 启动身份未知时须保库     |
| 新增API专用Windows Job生命周期 | 可控制整棵进程树   | 需要新增持有与回收实现 | 不应放宽原Worker工具 | 仍可调用正常入口         | 增加资源脚手架与审查负担 |

采用第一种。浏览器仍用既有有界Job运行器管理自身进程树；API仅停止本次启动且核对过身份的原生句柄，不能称为优雅关闭。

## 数据和范围

只创建并清理一个自己持有OID、owner和COMMENT标识的新随机TEST空库，正常迁移到0040。准备阶段复用正常业务writer生成历史合成日线、两算法、同草稿v1/v2、样本不足、暂停／停止／归档版本。历史时钟仅限父准备上下文，退出后恢复；API没有时钟补丁或夹具入口，原历史任务及观察保持日期，不伪造当前在线。

再用实际UTC创建一个最新的未发布编辑草稿，并正常打开一个仅现金TEST策略账户，不提交订单、不成交，不为账户数引入基准下单实验。API关闭六项运行开关和独立query开关，不启动Worker或外采。默认real总览为空；显式fixture总览才读取TEST版本，编辑器原有全草稿列表不冒充按总览scope过滤。

## 正常服务和浏览器

固定 `127.0.0.1:8046` 必须无监听。正常 `scripts/start-backend.ps1 -Port 8046` 启动，绑定实际启动时间内的新PID、原监听身份及两次runtime包围ready的握手。静态文件直接来自 `frontend/dist`。完整目录在准备结束后封存，关闭后台写者；API及浏览器全过程不能更改62表、91项保护和13序列。

四个实际Playwright项目为1440/1024/390/305，四worker仅用于同步故障阶段。所有允许的请求使用route.continue；禁止route.fulfill、代请求、外网、写方法、WebSocket和Service Worker。不安装测试时钟。验证默认real与显式fixture、同页展开、全部筛选、精确版本跳转与返回，以及修改但不提交的真实草稿仍保持输入。

每个项目完成读取后写自己的ready文件并等待。父进程确认四个ready后核对并停止原API，确认退出和端口空闲，再写stopped文件；四个已打开页面实际刷新失败，撤下当前状态／账户数并保留带时点的静态目录和脏输入。四个offline文件齐备后，父进程以同一正常入口重新启动同一owned库；runtime新实例与旧source／schema／target一致。页面手动刷新恢复读取，不自动重载或丢输入。

## 测试协议

测试入口使用 `LAICAI_STRATEGY_OVERVIEW_LIVE=1`、`LAICAI_E2E_DATABASE_ISOLATED=1` 和私密 `LAICAI_STRATEGY_OVERVIEW_LIVE_TEST_ADMIN_URL`；逻辑admin占位库为 `laicai_test_strategy_overview_live_admin`，不连接该占位库。无开关时必须在资源IO前跳过。

父进程写新 `browser-manifest.json`：`contract=strategy-overview-live/v1`、`api_origin`、实际UTC `created_at`、首轮完整 `runtime`、构建 `assets`、`expected`、`control_nonce`。expected含实际HTTP读取的含归档overview、编辑草稿和精确版本目标；不把动态checked_at／expires_at逐字匹配成旧值。browser收到manifest绝对路径和SHA256，全部控制文件绑定该hash和nonce。

控制文件为 `browser-ready-{project}.json`、`server-stopped.json`、`browser-offline-{project}.json`、`server-restarted.json`。统一 `contract=strategy-overview-live-control/v1`，含phase、nonce、manifest_sha256；项目文件另含project，服务重启文件另含实际新runtime。文件为当前独占产物，不提供HTTP控制端点。

父进程同时观察浏览器原始运行句柄；提前失败不能继续等待旧文件或重启。浏览器总预算120秒，单项目95秒；正常启动单次30秒，停止与退出另有界。任一身份、子进程退出或清理未知都保留owned库，不强制断连。最终核验正常HTTP响应、四份原始浏览器proof／截图与构建字节、完整目录不变和资源缺席，再更新实施状态。

## 验收清单

- [x] 正常历史writer和仅现金账户、实际UTC未发布草稿。
- [x] 正常启动与新实例重启、真实时钟及全部关闭开关。
- [x] 四宽真实HTTP筛选／跳转／输入保持与停止恢复。
- [x] 原目录／序列保持、独立清理审查、文档同步。

[有限验收](acceptance-strategy-overview-service-20261021.md)已完成。前两轮测试白名单／空日志／控制读取失败保留原记录；仅自有控制文件的Windows共享冲突可在原总期限内最多重试2秒，不修改权限、忽略坏内容或扩大资源范围。

本次不证明长期Worker、正式交易窗口、实时市场数据、多日稳定、日常0033切换或完整T19；不以旧的DTO重放结果替代本次链路。
