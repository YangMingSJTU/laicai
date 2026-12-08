# 无需调仓回执与决策历史：模块验收

日期：2026-10-11。T16E 工程单元通过；完整模拟盘、持续 Worker 与真实正式前瞻仍未完成。

## 设计与交付

只保存可变窗口会丢失先前结果；把无需交易写成财务 no-op 又会扩大账本修订语义。因此增加独立不可变回执，正常迁移 `0028_decision_receipts` 接在 `0027` 后。当前金融清单为 `forward-account/v7`，保留旧库及原绑定，不重标、不降级复用。

共享 Decimal 规划器区分 `TARGET_ALREADY_MET`、`CASH_RESERVE_LIMIT`、`BELOW_LOT_SIZE`。零目标但已有仓位仍生成卖出计划；坏输入、过期或缺少证据不能转换成无需交易。回执绑定精确注册观察、原窗口/恢复 epoch、财务事实前缀、规则/日历和来源数学；内容哈希不能代替独立复验。

回执、窗口终止、下一窗口推进和幂等命令同事务发布，同账户/收盘及窗口唯一，触发器禁止改写。计算、写入和推进后再次检查原截止，不延长观察、下单或执行机会。无需交易不生成订单/确认任务，不改现金、冻结或财务 revision。下一窗口缺覆盖使用独立诊断字段，不覆盖本次完成原因。

统一历史直接投影既有 submit 事实与新回执，不重复存储订单。GET 使用 `REPEATABLE READ READ ONLY`，不锁财务头、不调用 provider；固定财务/回执双水位的游标绑定数据库、账户、模式、页长及成员指纹。实时下一窗口独立读取，原账本导出不变。

页面常显最近完成结果、原因、时点与下一窗口；来源及历史原地展开，60 秒独立轮询。追加不串上下文，失败保留明确过期标记，权限撤回隐藏缓存，切换账户取消旧请求。确认任务终止失败仍显示冻结金额及调查提示，不误称资金已释放。

## 隔离验收与数据边界

源库 `laicai_test_decision_receipts_accepted20261011` 使用三个明确 `TEST:` 账户和私有合成来源。历史时钟仅在播种作用域注入，执行真实注册发布/调度事务后恢复；没有 Worker 进程、网络金融 provider 或真实业务审批。预览不能重新安装播种时钟或来源。

- 目标已满足账户 `f20fe7d9-eea8-465a-b765-1795e003051b`：三个决策窗口留下三份回执，revision 始终为 2，无订单、无冻结。最近合成决策收盘为 10-11 09:00 UTC，消费为 10:00:02 UTC。
- 已提交账户 `f0075795-3063-48c6-92d7-ddc934f4474d`：revision 3，一笔 accepted 订单，冻结 90,000；本模块没有确认该订单。
- 不足交易单位账户 `39aa1cb5-def0-4dbd-9c3e-131c53bd7fd7`：本金 100、revision 2，一份回执，无订单或冻结。

保留基线与清单为 `artifacts/decision-receipts-{baseline,manifest}-20261011.json`。全库指纹为 `8a562f12fe63a77e3c418cbcdf380299f7c1597dd2001a2cabfae9262acfacc3`；API、浏览器和审计前后均一致。不得重新播种或用未来时钟测试污染该库。

## 实际验证

- 后端最终非 Worker 全量：**4752 通过、6 个 live opt-in 跳过、4 个 Worker 进程案例排除**，335.09 秒；`artifacts/decision-receipts-backend-worker-free-20261011.xml`。专项含 45 个纯合同、85 个实际 PG 调度回归及 19 个实际 PG 存储/历史案例，已包含在全量中，不相加。
- 前端：46 文件、**1330 通过**，新增 118；TypeScript、ESLint、Prettier 和生产构建通过。报告 `artifacts/decision-activity-frontend-20261011.xml`。
- 常规浏览器：**79 通过、97 个 opt-in 跳过**，46.4 秒；仅复用日常 5173，无 webServer 或 Worker 启动。
- 专用只读浏览器：**3 通过、0 跳过**，7.6 秒；1440×900、1024×768、390×844 各访问三个账户，全部同源 GET，无页面异常或横向溢出，水位/财务状态不变。报告 `artifacts/decision-receipts-readonly-20261011.xml`，六张核心/展开截图由实施与主线程人工查看。
- Ruff、格式及 `git diff --check` 通过。上游 Starlette/httpx/AnyIO 弃用警告和已有大包提示仍在，不代表性能验收完成。

最终入口 `index-BIWQ8v_I.js` / `index-BjbvxB1n.css`，JS SHA-256 为 `bd366a3222605760a2d34c96371847b65b9921878f8388b66427ef770ec07b85`。

![桌面核心结果](assets/decision-receipts-core-1440.png)

已完成结果不会被下一等待窗口替换；核心先展示，完整证据下滚展开。

![手机同页展开证据](assets/decision-receipts-source-390.png)

来源编号自然换行，无新详情页或横向滚动。另有[平板核心](assets/decision-receipts-core-1024.png)、[手机核心](assets/decision-receipts-core-390.png)、[桌面展开](assets/decision-receipts-source-1440.png)及[平板展开](assets/decision-receipts-source-1024.png)。

## 备份恢复与当前入口

实际使用 PostgreSQL 17.11 `pg_dump -Fc`，恢复至全新 `laicai_test_decision_receipts_restore20261011`，不覆盖已有目标、不使用 `--clean` 或禁用触发器。45 表、44 个正常启用触发器、全行/结构/序列指纹及历史 DTO 一致，读前后不变。摘要 `artifacts/decision-receipts-restore-20261011.json`。实际降级未执行。

备份 `artifacts/decision-receipts-20261011.dump` 为 282354 字节，SHA-256 `e724ad30a7d41668eab8575957e850f11d17748b4f9d8539108ef934dd9cd12b`；源库、恢复库、备份及失败测试库均保留。

当前 [8036 只读预览](http://127.0.0.1:8036/?page=simulation&simulation_scope=fixture&account=f20fe7d9-eea8-465a-b765-1795e003051b) 由 `accept_decision_receipts:create_preview` 提供，精确隔离库校验、GET/HEAD-only、SQL SELECT/SHOW-only，采集与模拟开关关闭。复验命令及两层 opt-in 见[后端说明](../backend/README.md#no-trade-receipts-and-unified-decision-history-t16e)。只停止此前自己拥有的 8035 预览，保留其数据；日常 8000/5173 和 Worker 未切换。

## 未完成与安全记录

合成工程验收不是实际历史交易、真实开盘证据或正式收益。当前仍缺真实模拟四类可信装载器/独立许可、同一当前账户的实际分红拆合组合验收、持续后台与中断恢复、日常切换、完整 PRD 和服务器安全恢复；T15/T16/T18/T19 总项不勾选。历史读取目前完整验证水位内记录，增长后的页内验证/共享前缀缓存列为后续性能项。

本轮一次 PG 专项误用数据库角色，在测试体运行前失败；第三方长诊断输出了本机连接凭据。失败 JUnit 已脱敏并核对，后续使用正确角色及简短堆栈，用户已告知。尚未轮换口令，需协调日常服务使用方及残留排查；没有擅改共享凭据，产物脱敏不等于原凭据已失效。
