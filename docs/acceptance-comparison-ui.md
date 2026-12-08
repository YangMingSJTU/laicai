# T17C-3｜同页收益与衍生导出

首次记录：2026-09-22；最终页面验收：2026-09-29。状态：**T17C-3 与 T17C 工程单元验收通过**。全部金融数据为 TEST 合成数据，不表示真实来源获准或正式前瞻启用；整个 T17 仍未完成。

09-29 17:21 用户明确要求后，原数据库、日常服务与只读 8022 已恢复并核验就绪，见[本地恢复记录](local-service-recovery-20260929.md)。随后完成浏览器、下载、三视口人工复核及整库只读核验，结果见下文。后台生成、备份和恢复结果仍为 09-22 的历史证据，不混称本轮重跑。

## 09-29 续查与修复（服务恢复前阶段）

- 已复现并修复当前/历史视图共享同一报告 ID 时沿用裁剪区间的问题。点击历史行打开完整报告，返回当前结果也重置区间；上下文变化同时取消旧下载。两个新回归在修复前均失败，修复后面板 26 项通过。
- 已复现并修复近 30/90 日快捷区间用 `Date.parse` 截断微秒、错误包含边界前 1 微秒时点的问题。改为整数微秒比较，只选择既有时点；新增 12 项覆盖边界前/等于/后、UTC 表示、月界、短报告与单点，金融数值和 NAV 不重算。
- 浏览器 scope 检查改为同一文档内 URL/popstate 切换并验证 `performance.timeOrigin` 不变，不再通过整页重新加载掩盖缓存串用；继续保持 8022 专用地址与真实读取，无路由模拟。
- 后续独立复核发现并修复图表生命周期异常：延迟初始化与窗口缩放异常原本越过 React 错误边界，首次绘制异常未注册资源清理。三个回归先失败后通过；现由状态把异常交给图表专用边界，停止排队回调并释放 observer/图表实例。新增 5 项覆盖初始/延迟失败、缩放、清理与真实面板集成；摘要不变、详情可展开、导出按钮可用，历史切换可重新绘图。不把按钮可用当作真实下载已通过。
- 最新前端全量 **613 项通过**（32 文件、16.80 秒，比 09-22 新增 19 项），ESLint、Prettier、TypeScript 与生产构建通过；新产物 `index-BFNjvqOW.js` 为 556.00 kB，原体积警告仍在。图表生命周期及集成 10 项另经独立复核通过。6 项真实浏览器测试仅完成静态检查和收集，未执行。未改后端，因此没有在数据库停止时运行一个跳过集成项的“全量”来替代旧证据。
- 26 个冻结源文件/锁文件与 C3 封存相同，备份和源码归档 SHA-256 均仍与下文一致。本轮未连接数据库，不把文件指纹复核当作新的恢复演练。
- 仍未运行浏览器、生成截图或通过视觉验收，也没有尝试重启之前被拒绝的服务。

## 本次实现

- 账户页前部展示策略区间收益、独立买入持有基准与收益差（百分点），下接蓝色策略线、灰色基准虚线；费用、逐点引用、历史及版本说明均在本页展开。
- 曲线绘制固定报告原 NAV，不按选中区间重新归一。空值断线、不平滑、不补零；零净值、开户点和单独一个有效点都保留。图表异常不阻断摘要与导出。
- 全部、近 30/90 日与自定义范围只选择报告已有时点；显示精确 UTC 起止，保留微秒。摘要、图表、日点及下载共享同一个报告和区间。期初 NAV 为零或端点不可比时，不计算区间收益；中间缺日则保留有效端点收益并明确整体不完整。
- 当前报告与最新发表版本分开；后台等待、阻断、待重算时不默认展示旧收益。历史需主动选择且标注“非当前结果”；分页失败不替换已选报告。账户、范围及刷新切换会隔离迟到响应并取消旧下载。
- 新增只读 `GET /api/v1/simulations/accounts/{strategy_id}/comparison-reports/{report_id}/export`，支持 CSV/JSON 和精确区间。只导出固定报告的衍生结果，不查来源或账本；CSV 保留原精度和空值、UTF-8 BOM 与公式注入保护，JSON 明确衍生契约。响应回执绑定报告、配对、起止、获知与发布时间。
- 没有新增依赖、迁移或生产来源授权。26 个冻结源文件/锁文件与 T17C-2 封存一致；没有修改旧不可变历史。

## 09-22 历史验证

- 前端全量 **594 项通过**，较 C2 新增 168 项：接口与类型 107、图表 28、展示格式 9、面板交互 24。ESLint、Prettier、TypeScript 与生产构建通过。
- 后端最终全量 **2,737 项通过，无跳过**，耗时 219.92 秒；较 C2 新增 77 项（导出 29、验收工具保护 48）。初轮 2,689 项通过后，复跑已纳入只读实例防护。
- 28 项脚本检查通过；Ruff 与 214 个 Python 文件格式检查、`git diff --check` 通过。原有两条 Starlette/AnyIO 弃用警告仍在；主 JS 555.75 kB 的构建体积警告保留，不宣称性能验收通过。
- **浏览器尚未运行**：62 项模拟接口回归（其中新增 6 项）和 6 项真实 API 浏览器测试已编写、可收集，仅静态检查通过。这不是 68 项浏览器通过，也没有本轮截图或人工视觉验收结论。
- 另一次无监听 ASGI 只读进程 44692 取得真实账户、基准、历史、全区间/裁剪/单点及导出响应；1,032 条 SQL 全为 SELECT，指纹不变。前端生产解析器直接核验两组响应，12 份记录的 CSV/JSON 导出经内存 fetch 适配后 Blob 字节一致。证据为 `offline-contracts.json` / `offline-parser-validation.json`；没有浏览器下载，不替代上述页面验收。

## 独立后台与只读服务证据

新库 `laicai_test_comparison_ui20260922`（回环 PostgreSQL 15434，0017），不与未来时钟全量测试库混用。原始记录：`frontend/artifacts/t17c3-comparison-ui20260922/`。

历史准备使用明确 TEST 人工日历，包含周末，不表示真实证券交易日。开户 2026-09-18 16:00 UTC，三个收盘点为 09-19/20/21 15:00 UTC。两个实际比较进程使用未修改的系统时间；不宣称真实提前下单。

| 过程 | PID | 验证结果 |
|---|---:|---|
| 历史 TEST 准备 | 48076 | 两对四账户，11 份不可变日估值 |
| 首次后台比较 | 17144 | 生成完整、内部缺日四点报告各一份 |
| 重复后台执行 | 13400 | 报告 ID、数量、金融事实及来源不变 |
| 无来源 ASGI 读取与导出 | 5740 | 802 条 SQL 全为 SELECT，整库指纹不变 |
| 专用只读边界 | 8756 | 写方法返回 405，GET 内模拟 UPDATE 被拒，指纹不变 |

两组策略权益均为 100,000；完整基准三日权益依次为 114,160 / 113,360 / 114,560，末端 NAV 1.1456、累计费用 20、净分红 180、分红税 20；全区间收益差 −14.56 个百分点。缺日组没有中间那天的基准估值，两个 NAV 均为 null，而不是补零或借用其他日价格。

独立审查发现验收专用实例原本仍挂载写接口，已修复：专用中间件拒绝非 GET/HEAD，实际数据库引擎安装 SQL 写入防护，同时禁用来源加载和报告刷新。诊断探针只存在于安全测试 app，不暴露到网络实例。生产应用的正常账户操作未被此验收限制改动。

## 备份、恢复与封存

- 新备份 `.tools/backups/comparison-ui-accepted-20260922.dump`：276,077 bytes，SHA-256 `1352c53c253f028b681e3993237abde90c383bc6997e836b9a7b553007fed68b`。
- 恢复库 `laicai_test_comparison_ui_restore20260922`：42 表、40 个触发器、全部行与 schema 相同；完整指纹 `c46e2c73df163e6d4a18abf8127a844d422eec3f00a5a8949efd27b7634cf723`。
- 运行包 `.tools/backups/runtime-t17c3-v1-20260922.zip`：276,692 bytes，SHA-256 `d25f0098dc48914a09982fcaa3edcf564911f9702de52418666165873c9a8c44`。
- 独立进程 29044 从解包目录导入代码，核验 11 份估值、重算 2 份比较报告；239 条 SQL 全为 SELECT，回滚后指纹不变。无 provider 或当前审批；运行清单仍为 `334a1540c53c5d9d7b93b719f3d63cf047ba19d8ab79c0970d08c6ecc17a8af1`。
- 旧源库、恢复库、备份和封存包均保留。详见同目录 `restore-audit.md`。

## 09-29 浏览器与视觉验收

最终复跑：模拟接口回归 **62 项通过，24.7 秒**；真实 API 浏览器 **6 项通过，34.2 秒**，均无跳过、失败或重试。真实套件仅访问独立 8022 和原 TEST 库，没有路由模拟、播种、后台计算或来源批准。日常 8000/5173 不参与该套验收。

| 范围 | 实际验证 |
| --- | --- |
| 三视口 | 1440×900、1024×768、390×844；完整/中间缺日各一组，摘要、曲线与明细同页可读，无横溢出 |
| 精确区间 | 完整、裁剪、单点；端点缺失显示空值，中间缺失断线且保留有效端点收益 |
| 真实下载 | 10 份 CSV/JSON：完整组全区间/裁剪/单点 6 份，缺日组全区间/缺失端点 4 份；逐字段、空值、原精度、BOM 与响应回执一致 |
| 视图隔离 | 当前/历史同 ID 切换重置区间，刷新与重载保持固定数据；快速账户切换及同一文档内真实/夹具 scope 切换不串用报告 |
| 只读边界 | 浏览器记录的 201 次 API 请求全部 GET，无 console/page error；前后 API 状态一致，随后独立核验整库指纹 |

JSON 报告位于 `frontend/artifacts/t17c3-comparison-ui20260922/browser-{mock,live}-20260929.json`；live 报告保留实际下载字节、请求记录及读取前后状态附件。实际下载 10 份与 09-22 离线适配验证的 12 份是不同证据。

初轮长面板 `locator.screenshot` 捕获使固定导航落入长图中间，未作为通过证据。最终截图只进行真实滚动，不隐藏导航或辅助链接、不改 CSS；增加导航遮挡与页面宽度断言，保存完整页、核心视口、曲线、展开视口和展开整页共 **30 张 PNG** 至 `browser-accepted20260929/`。人工逐张复核全部 **18 张正常视口图**，另查看三种宽度各一张整页概览；未把长图缩略图当作逐字检查。

页面示例：[桌面核心](assets/accepted-comparison-complete-1440.png)、[平板核心](assets/accepted-comparison-complete-1024.png)、[手机核心](assets/accepted-comparison-complete-390.png)、[手机缺日提示](assets/accepted-comparison-missing-390.png)、[缺口曲线](assets/accepted-comparison-missing-390-chart.png)、[原地展开费用](assets/accepted-comparison-complete-390-expanded.png)。蓝色策略线、灰色基准线及缺日独立末点可辨识，费用表未重复扣减权益。

09-29 09:36:41 UTC 最终数据库审计使用 `REPEATABLE READ READ ONLY` 并显式回滚：42 表、40 触发器；4 账户、14 事实、18 命令、2 配对、11 估值、2 比较报告、2 比较任务。整库与 schema 指纹同时等于 09-22 封存及本轮 09:28:50 UTC 采样，整库仍为 `c46e2c73df163e6d4a18abf8127a844d422eec3f00a5a8949efd27b7634cf723`。首轮采样发生在初轮浏览器期间，不伪称严格的执行前快照；两次结果见 `browser-readonly-audit-20260929.json`。本轮没有重新备份或恢复。

边界：近 30/90 日、零 NAV、后台等待/阻断、历史分页失败及迟到请求由此前单元测试覆盖，不冒称本次只有四时点的真实库逐一覆盖。613 项前端单测为 09-29 修复阶段结果，本次仅修改测试截图辅助和文档；其他历史 live 套件未重跑。真实来源与正式前瞻仍未通过，未推送或部署。

## 复跑与服务恢复参考

下方保留恢复操作参考；当前服务已运行，不重复启动。已有数据不可再次执行 `--stage all` 或 `seed`，也不可对该库运行未来时钟测试。当前前端已构建；浏览器验收期间不重建 `frontend/dist`。

**历史恢复前提（09-29 早些时候）：** 当时没有 PostgreSQL 进程，15433/15434 无监听。原 15434 集群目录为 `.tools/pgdata-test-t16b`，由其保留的 `postmaster.opts` 核实；旧 `postmaster.pid` 的 `ready` 文本不是运行证据。现已从此原集群恢复，未重新初始化、覆盖已验收库或手工删除 PID 文件。以下命令仅供以后再次确认停止后使用：

```powershell
& .tools/postgresql-17.11/pgsql/bin/pg_ctl.exe -D 'D:/GitHub/laicai/.tools/pgdata-test-t16b' status
# 仅在确认该集群已停止、15434 未被其他进程占用时执行：
& .tools/postgresql-17.11/pgsql/bin/pg_ctl.exe -D 'D:/GitHub/laicai/.tools/pgdata-test-t16b' -l 'D:/GitHub/laicai/.tools/comparison-review-postgres.log' -o '-h 127.0.0.1 -p 15434' -w start
& .tools/postgresql-17.11/pgsql/bin/pg_isready.exe -h 127.0.0.1 -p 15434
```

端口就绪不代替数据库校验；下方专用 helper 还会核对精确数据库身份、迁移状态和 TEST manifest。启动失败时保留日志与原目录，不改端口碰运气。旧报告按原获知时点校验，日期推后不要求重新播种或修改旧报告。

先在仓库根目录的本机 PowerShell 手动配置测试库（密码不会输出），前台运行专用只读服务：

```powershell
$taskPgPassword = (Get-Content -LiteralPath '.tools/pg-init-password' -Raw).Trim()
$env:LAICAI_DATABASE_URL = "postgresql+psycopg://laicai:$taskPgPassword@127.0.0.1:15434/laicai_test_comparison_ui20260922"
$env:LAICAI_COMPARISON_LIVE_E2E = '1'
$env:LAICAI_E2E_DATABASE_ISOLATED = '1'
& backend/.venv/Scripts/python.exe backend/tests/accept_comparison_ui.py --stage serve --output frontend/artifacts/t17c3-comparison-ui20260922
```

页面地址为 `http://127.0.0.1:8022/?page=simulation&simulation_scope=fixture`，仅 TEST 合成验收。服务独占回环端口，Ctrl+C 停止；正常产品环境不使用这个测试 helper。

在另一个终端设置相同三个环境变量，再运行：

```powershell
$env:LAICAI_COMPARISON_E2E_MANIFEST = 'D:/GitHub/laicai/frontend/artifacts/t17c3-comparison-ui20260922/ui.json'
Set-Location frontend
npx playwright test --config=playwright.comparison-mock.config.ts
npx playwright test --config=playwright.comparison.config.ts
```

最终执行另使用 `--reporter=list,json`，通过 `PLAYWRIGHT_JSON_OUTPUT_FILE` 指向新的证据文件，保留附件；后续复跑应使用新文件名并先保留截图，避免覆盖本次验收记录。真实数据来源与正式前瞻门槛仍未通过；未推送或部署。
