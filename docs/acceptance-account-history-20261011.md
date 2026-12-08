# 账户历史、冻结发布与独立账本验收

> 历史 v5 验收证据：本记录对应的 53 账户库、矩阵库及 8032/8033 不是当前运行入口。T16D 已采用 `forward-account/v6`，当前只读预览和新库恢复见[注册观察接线验收](acceptance-registered-account-bridge-20261011.md)。保留旧历史与绑定，不按本文重新播种或改标签复用。

## 范围与设计

本单元补齐 T19 的账户账本导出与 AC-01 的账户浏览上下文，不代表真实前瞻模拟或全产品验收完成。没有新增迁移、重写金融核心、改变来源审批或修改已有业务历史。

两项取舍：导出复用现有账户完整重放，而非维护第二套账本；分页采用固定上界与成员指纹，而非新增会话表或只保存在进程内的缓存。前者保证版本和金额一致，后者可在服务重启后继续读取。轻量成员校验随账户数增长，适用于当前单用户规模；每次只重放当页账户。

## 交付能力

- 同页追加账户，超过 50 个不再不可达。列表固定成员，余额与状态仍为读取时的当前值；新开户在原上界外不挤走旧成员。
- 上界内成员或归档资格变化明确返回 `ACCOUNT_LIST_CONTEXT_CHANGED`，用户刷新后重新取得范围，不静默重复或漏项。包含归档时仅归档标记变化不改变成员资格。
- `account`、`include_archived`、`accounts_context` 保留选择和筛选。直链可读取首批之外的账户；失效链接明确报错，不跳到另一账户。
- “持仓与账本”提供 JSON/CSV。请求必须携带已读 `expected_revision`；服务锁内重放、核对冻结绑定及缓存，版本变化返回 409。
- 报表保留初始本金、币种、固定水位、现金/冻结/持仓、应收/应付、全部事件、订单、操作事实与来源标识。`ledger_id` 由内容确定，不混入下载时钟。
- 十进制精度不丢失，时间为 UTC；CSV 使用 UTF-8 BOM 并防范公式注入。原始行情、完整回执、规则绑定、传输幂等键和凭据不导出。这是对账文件，不是可恢复备份。

接口：`GET /api/v1/simulations/accounts/{id}/export?scope=fixture&format=json&expected_revision=2`。真实账户仍未开放，下载不能绕过 TEST 专用库、范围或环境校验。

## 独立数据库与实际证据

专用数据库：`laicai_test_ledger_ui20261011`，当前结构 `0026_strategy_observations`。53 个账户全部为明确 TEST 身份：51 个空账户、一个部分成交账户、一个缺证据账户。私有夹具仅在构造历史提交时使用合成时钟；有限确认使用真实系统时间，未启动 Worker。

部分成交：申报 700 份，成交 200 份、取消余量 500，交易费用 20，现金 79,980；缺证据账户仍冻结 90,000，不制造成交或释放资金。两者均为合成机制，不是真实证券业绩。

53 个账户的创建清单与只读基线在 `artifacts/account-ledger-manifest-20261011.json`、`artifacts/account-ledger-baseline-20261011.json`。基线覆盖 43 张 public 表、42 个触发器及完整结构、序列状态；不打印凭据或业务原始行。

## 账户历史阶段验证结果（保留记录）

- 后端完整回归 **3,760 passed / 4 明确 opt-in skipped**，317.81 秒；既有两项 Starlette/AnyIO 弃用警告。账本导出与分页专项 61 项通过，覆盖真实 HTTP/PostgreSQL 的部分成交、待证据、分红应收/实收/税、版本冲突和只读 SQL。
- 前端完整回归 **1,066 passed / 40 文件**；常规浏览器 **79 passed / 82 opt-in skipped**。跳过不计为真实验收通过。
- 8032 真实 HTTP/PG 与已构建页面只读验收 **4 passed**，覆盖 1440、1024、390 三视口的追加分页、首批之外直链、刷新恢复及两种实际下载；失效账户不会替换为另一账户。所有 API 请求均为 GET，无接口夹具响应或 Worker。
- 追加分页 503 保留已读账本及展开状态；资格变化 409 明确刷新。迟到分页/生命周期响应不覆盖用户后来选择；无效链接可以在原页重新选择有效账户。
- 读后全部表、结构与序列指纹不变：`b2257bcec30c48cebf0c474c3d08785473d26531e073acbcac935b7ca98c9648`。
- Ruff、格式、ESLint、Prettier、TypeScript、生产构建与 `git diff --check` 通过；既有大于 500 kB 的前端分块警告仍在。

报告：`artifacts/account-history-backend-final-20261011.xml`、`artifacts/account-history-frontend-20261011.xml`、`artifacts/account-history-ordinary-e2e-20261011/`、`artifacts/account-ledger-readonly-20261011/`、`artifacts/account-ledger-audit-20261011.json`。

8030 的本次隔离研究 API 已按原数据库配置重启并提供同一最新构建，真实账户列表仍为空、范围仍为 real；此前真实预测门禁三视口只读回归另 **3 passed**。日常 8000/5173、旧日常 Worker 和 0017 数据库未切换，未借本次下载模块启动持续 Worker。

三张最终稳定状态截图已人工检查：[桌面](assets/account-ledger-1440.png)、[平板](assets/account-ledger-1024.png)、[手机](assets/account-ledger-390.png)。

## 当前版本部分成交账户备份恢复

实际 `pg_dump -Fc` 至新文件 `artifacts/account-ledger-20261011.dump`，256,047 字节；SHA-256 为 `f2986393f1d66d57ea88c2159e3ec3b15d33a79458ceb3d1a1067abfba764d69`。恢复至全新独立 `laicai_test_ledger_restore20261011`，未覆盖、降级或改标签复用旧库。

新进程以当前金融代码重放全部 53 个账户，两个数据库的全部 JSON/CSV 逐字节一致；部分成交与冻结资金分别保持 200/500 份、79,980 现金和 90,000 冻结。完整 43 表/42 触发器、列、约束、索引、函数及序列一致，读后仍一致。结构指纹 `36ecff038cb075726f51d863000dbd651ab77765b0883268e4095efd800f35f1`。证据为 `artifacts/account-ledger-restore-20261011.json`。

复核命令（先设置两个专用数据库 URL，不打印密码）：

```powershell
$env:LAICAI_ACCOUNT_LEDGER_LIVE_E2E = '1'
$env:LAICAI_E2E_DATABASE_ISOLATED = '1'
$env:PYTHONPATH = 'D:/GitHub/laicai/backend/src;D:/GitHub/laicai/backend/tests;D:/GitHub/laicai'
backend/.venv/Scripts/python.exe backend/tests/account_ledger_acceptance.py audit
backend/.venv/Scripts/python.exe backend/tests/verify_account_ledger_restore.py
```

`LAICAI_DATABASE_URL` 必须指向上述源库，`LAICAI_LEDGER_RESTORE_DATABASE_URL` 必须指向上述新恢复库。不要对已验收库重复播种或运行未来时钟扫描测试。

## 双策略双币种独立实验

本次采用“持久化实验矩阵＋真实浏览器”方案，补足仅后端隔离测试无法证明的可见版本、币种和下载归属；不修改冻结金融模块、运行清单或迁移。账户核心区显示绑定算法与发布 vN，原页展开显示发布时间和双指纹，明确区别账户对象修订号。六字段仅新增于详情，列表和导出合同不变。原 53 账户逐一读取，与不可变发布行一致，整库指纹不变。

新专用库 `laicai_test_account_matrix20261011` 为两种 TEST ETF 身份建立双均线/价格动量 × CNY/USD 四个实验：**四个可见策略账户、四个隐藏独立基准账户**，不是四个总账户。每种币种自己的两个策略共享同一正式封存输入；跨币种身份、来源、日历、规则及审批分开。先建立双均线账本，再发布价格动量，原双均线财务绑定与市场输出指纹不变。

合成历史时钟仅用于私有准备。开户后另发布正式 TEST 输入，再提交策略订单；有限成交确认、估值和固定比较均使用系统 UTC，未启动 Worker。重复确认和报告不会追加重复事实。四策略结果由独立 Decimal 运算逐项重算，未调用产品评估器、申报计划器或财务核心：

| 合成实验     | 成交份额 |     现金 | 交易费用 | 期末权益 |
| ------------ | -------: | -------: | -------: | -------: |
| CNY 双均线   |      700 |   29,930 |       70 |  117,430 |
| CNY 价格动量 |      300 |   69,970 |       30 |  107,470 |
| USD 双均线   |      500 |  5,485.5 |     14.5 | 21,485.5 |
| USD 价格动量 |      200 | 14,194.2 |      5.8 | 20,594.2 |

以上仅为声明的无最低费、无税、无滑点合成买入案例，**不是证券业绩、真实收益或汇率换算**。CNY 成交证据确认 USD 订单、USD 规则创建 CNY 账户、CNY 审批批准 USD 估值分别拒绝，八个账本事实与余额不变。

准备阶段的最终计数和 manifest 校验在同一数据库事务提交前完成。数据库与文件系统不是同一原子资源：提交后指纹/独占文件写入失败明确报告 `MATRIX_DATABASE_COMMITTED_ARTIFACTS_INCOMPLETE`，保留已提交数据库，不自动重播种或覆盖。审计允许既有账户重构的 SELECT 读锁，但拦截写 SQL，并核对全部 43 表、42 触发器、结构与序列。

实际证据：

- 元数据 37 项、矩阵边界 85 项、真实冷 API/PG 独立数学 1 项，合计 **123 passed**；报告 `artifacts/account-matrix-focused-final-20261011.xml`。
- 当前后端非 Worker 全量 **3,992 passed / 6 显式 opt-in skipped / 4 Worker 案例 deselected，315.23 秒**；从 `backend/` cwd、仅 `src/tests` Python 路径运行，报告 `artifacts/account-matrix-backend-verified-worker-free-20261011.xml`。两种健康 Worker 在另一次单独批准的烟测中验证，回测/研究 Worker 本轮未运行；保留既有两项依赖弃用警告。
- 首次全量发现旧基准列表测试假设“新账户必在首屏”，累计测试账户超过 50 后不成立。仅修正测试为沿固定上下文游标读取全部页，同时核对不重复、基准不可见及新账户可达；没有改产品分页、提高限制或清空历史。该文件 6 项先独立通过，再通过上述全量，专项报告 `artifacts/account-matrix-list-pagination-regression-20261011.xml`。
- 前端 **1,093 passed**（2 workers），生产构建通过；常规浏览器 **79 passed / 88 条件 skipped**。跳过不算真实验收。
- 8033 已构建页面的 1440×900、1024×768、390×844 **3 项真实浏览器通过，44.6 秒**：四账户同页切换、直链及刷新、策略版本与币种、独立基准身份、固定收益报告、同页展开及 48 次实际 JSON/CSV 下载，均为 GET，无接口夹具响应或页面错误、无横向溢出。最终刷新后另等待实际图表画布完成，不把懒加载占位状态算作成图。
- 浏览器及冷 API 后全库指纹保持 `733d2059590fd92762a1b2a551b140921707feda917b34dbdf60d48fd6b4ef10`。保留 manifest、baseline、audit 与浏览器输出于 `artifacts/account-matrix-*`，不包含连接凭据。

六张实际视口截图已人工复核：账户核心区[桌面](assets/account-matrix-1440.png)、[平板](assets/account-matrix-1024.png)、[手机](assets/account-matrix-390.png)；同页下滚收益图[桌面](assets/account-matrix-comparison-1440.png)、[平板](assets/account-matrix-comparison-1024.png)、[手机](assets/account-matrix-comparison-390.png)。本次模块准备和页面验收没有启动 Worker。另一次用户单独批准的隔离健康烟测 **2 passed / 1 deselected，16.33 秒**，覆盖普通/研究模式各两次启动；测试进程已停止、随机空库全部按所有权校验清理，矩阵源库指纹不变。该结果不扩大为完整交易或持续后台验收，报告 `artifacts/process-isolation-approved-worker-final-20261011.xml`。此前一次本地命令路径错误在建库/Worker 启动前失败，未计入通过。

当前效果看 <http://127.0.0.1:8033/?page=simulation&simulation_scope=fixture>，只读 API 拒绝写入，不安装数据源。旧 8032 接口尚未加载新增字段，本机策略拒绝了重启，未停止原进程；请勿将它与新构建混用。日常 8000/5173、原日常 Worker 及 0017 库未切换。

范围仍限 AC-23/27 的组合工程子项：账户内部入口读取冻结发布配置，重新计算行情 Observation 的封存输入，**尚不消费注册 `StrategyObservation`**。本次不证明该自动接线、真实提前提交、浏览器关闭后的持续处理、正式模拟开放或服务器恢复。

## 未完成与下一步

此模块不授予真实模拟或数据衍生导出许可，也不证明浏览器关闭后的持续处理。T18 当前版本生产接线、实际未来窗口与持续进程、正式预测许可、T20 服务器安全恢复及 T19 全部 30 条 AC 仍按 TODO 独立验收。上述当前版本 TEST 部分成交恢复仅完成其对应子项，不把本机恢复扩大为服务器或正式前瞻交付。
