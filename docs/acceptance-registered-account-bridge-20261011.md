# 注册观察消费与账户闭环验收

日期：2026-10-11。范围：T16D 与 T18 的一个工程子单元；不是正式模拟开放或持续后台验收。

## 交付

自动决策只消费账户绑定发布、决策交易日和模式的有效正式 `StrategyObservation`。加载时重建完整注册输出，核对原成功研究任务/尝试、快照成员与时间；行情封存没有对应注册观察时等待，不能重新计算一个信号兜底。研究实例和金融账户的生命周期分别管理。

订单事实保存精确观察 ID、原发布证明及账户消费上下文。重放校验冻结证明、账户绑定、恢复周期和稳定订单身份，不查询后来研究任务状态。账户来源同页展开；JSON/CSV 只投影稳定 ID、时间、修订与指纹，不暴露完整发布回执。消费证据指纹包含账户上下文，不冒充纯策略输出指纹；观察有效期不延长下单截止。

冻结清单增加注册消费契约和观察计算契约，版本为 `forward-account/v6`。无需新迁移，结构仍为 `0026_strategy_observations`。旧账户、数据库、绑定及历史全部保留，当前环境不匹配明确拒绝，不升级标签或绕过不可变触发器。

## 实际隔离闭环

新建专库 `laicai_test_registered_bridge_accepted20261011`，从空库迁移，所有身份为 `TEST:`。正常服务函数完成两算法 × 两币种四实验，共四个可见策略账户和四个独立基准。注册发布走实际 `create_run → claim → prepare_observation → publish`，不伪造成功回执，不启动 Worker。

开户、恢复、注册发布和首次现金估值用明确的私有历史 TEST 时钟准备。确认、最终估值和比较恢复系统 UTC；原开盘不换日，重复调度/确认/报告不增加财务事实。行动证据为明确合成的完整空区间，不代表实际分红或拆合记账。不能把本次历史准备描述为真实提前提交或连续在线运行。

| 实验     | 剩余现金 | 最终权益 | 币种 |
| -------- | -------: | -------: | ---- |
| 双均线   |   29,930 |  117,430 | CNY  |
| 价格动量 |   69,970 |  107,470 | CNY  |
| 双均线   |  5,485.5 | 21,485.5 | USD  |
| 价格动量 | 14,194.2 | 20,594.2 | USD  |

这些仅是合成机制的独立 Decimal 核对，不是投资收益。不同币种不汇总。每份比较保留开户点及两个收盘点，不跳过初始收盘缺口。

保留的 manifest/baseline 位于 `artifacts/registered-account-bridge-{manifest,baseline}-20261011.json`，整库内容/结构/序列指纹为 `f016751ed003310756798385e2301eb5a81906d6164d25eb86acd67b5aa2f957`。已成功准备后禁止重复播种；只能只读审计。首次准备因价格动量需要 21 条历史样本而回滚，补齐私有夹具；比较也曾正确拒绝缺少初始收盘估值的区间，补做明确历史 TEST 估值后成功。验收 helper 的事务指纹调用和模型字段错误均在提交前回滚，未降低产品校验。

## 验证结果

- 隔离 PostgreSQL 专项：82 通过，16.94 秒，含原恢复/窗口回归与 12 项注册调度场景。
- 纯注册契约：120 通过；完整注册订单重放新增 41 通过，相关合同/规划/重放合计 295 通过。新增 41 项是在下述全量收集后独立执行，不混加为同一次全量。
- 后端非 Worker 全量：4152 通过、6 个明确 live 条件跳过、4 个 Worker 案例排除，290.67 秒；有限临时 API 重启烟测通过。报告 `artifacts/registered-account-bridge-backend-worker-free-20261011.xml`。
- 前端全量：42 文件、1122 项通过，46.60 秒；TypeScript、ESLint、Prettier 和生产构建通过。报告 `artifacts/registered-account-bridge-frontend-20261011.xml`。
- 生产入口：`index-Bs6Ca7j1.js`、`index-DT_92eqd.css`。已有大于 500 kB 主包提示未消除，不冒充性能验收。
- 常规浏览器：79 通过、88 个 opt-in 条件跳过，53.5 秒；未启用 live/Worker 套件。
- 新真实接口只读浏览器：1440×900、1024×768、390×844 共 3 通过，32.2 秒；四账户逐一核对，48 份实际 JSON/CSV 下载一致。全部 API 请求为同源 GET，冷读结果不变，六张截图均人工检查。最终结果目录 `artifacts/registered-bridge-readonly-final-20261011`；首轮相对选择器错误导致超时的 trace 单独保留，不覆盖或计入通过。
- 验收工具安全回归：146 项独立通过，不并入此前全量。只读实库审计逐项核对 8 账户、4 配对、4 有效正式注册观察、4 自动提交、4 已提交窗口、16 估值与 4 比较报告；全部引用和冻结指纹一致。报告 `artifacts/registered-bridge-acceptance-guards-20261011.xml`、`artifacts/registered-account-bridge-readonly-audit-20261011.json`。
- 旧 `laicai_test_ledger_ui20261011` 的 53 账户和 `laicai_test_account_matrix20261011` 的 8 账户库：实测全表内容、结构、序列与原 baseline 一致；这只证明未改动，不代表当前代码可读取旧冻结账户。

成功下单后，专项测试修改自身 `ResearchRun/Attempt` 投影、清空 ORM 缓存，并通过 SQL 监听确认账户重放及账本读取不查询研究任务表；账户结果及 JSON/CSV 逐字节不变。缺正式观察、其他发布/初始化观察、未来生成/登记、过期、恢复周期、研究/账户暂停隔离等失败路径分别验收。

![当前 TEST 账户核心区](assets/registered-bridge-core-1440.png)

核心区保留现金、冻结、费用和固定发布；详细追溯不挤占首屏。

![同页展开注册观察来源](assets/registered-bridge-source-1440.png)

观察身份、原生成/登记时间、研究修订与指纹在同页展开，手机自然换行；不是二级详情页。

## 备份恢复

当前 v6 闭环已实际备份恢复：`verify_registered_account_bridge_restore.py` 使用 PostgreSQL 17.11 的 `pg_dump -Fc`，恢复到全新 `laicai_test_registered_bridge_restore20261011`。目标已存在或产物已存在即拒绝，不使用 `--clean`、禁用触发器、重写历史或重标绑定。43 表、42 个非内部触发器定义、列/约束/索引/函数/序列的指纹与源库一致；8 账户完整重放、4 份账本及 4 份比较报告的 JSON/CSV 逐字节一致，双库读取前后均不变。

备份为 `artifacts/registered-account-bridge-20261011.dump`（336124 字节），SHA-256 为 `2afc4b1b4f20878f433b3e02827667638884f772f7dc01a32e4be4b555d22942`；实际恢复记录 `artifacts/registered-account-bridge-restore-20261011.json`。备份、源库、恢复库全部保留，不重复恢复覆盖。此项仍是合成当前版本机制，不是个人业务库恢复或服务器灾备验收。

共享结构指纹只包含触发器定义，故另外只读核对 `tgenabled`：双库 42 个非内部触发器全部为 `O`，无禁用或仅 replica 启用状态；执行重放和导出后仍一致。补验记录独立保存为 `artifacts/registered-account-bridge-restore-audit-20261011.json`，不覆盖原恢复记录或 baseline；触发器状态哈希 `ea1123114e2bda49294c473c3026eaf4a79dae50d886a6920b733473d5c822f2`。恢复工具新增 25 项安全回归通过，单独报告、不并入此前全量。

## 当前预览和边界

当前 GET-only 预览为 `http://127.0.0.1:8034/?page=simulation&simulation_scope=fixture`，工厂 `accept_registered_account_bridge:create_preview`。HTTP 禁止写入，SQL 只准 SELECT/SHOW；启动不播种、不加载批准器、不迁移、不启动 Worker。对应前端套件 `playwright.registered-bridge-readonly.config.ts` 也不操作服务或数据库。

历史 8032/8033 与矩阵/账本旧库保持原状，但金融冻结环境已不匹配当前版本，不能继续作为本轮可用预览。日常 8000/5173、日常 Worker 和原业务库未切换。本轮没有再次运行获准过的短时 Worker 测试，该单次授权已用完。

仍未完成：日常升级与持续 Worker、真实正式窗口/提前提交、真实开盘与公司行动/交易规则许可、同一当前链路的实际分红拆合记账、真实模拟开放、最终 PRD/服务器安全恢复验收。无交易信号目前只有窗口诊断，不是独立不可变消费回执。T15、T16 总项、T18 和 T19 保持未完成。
