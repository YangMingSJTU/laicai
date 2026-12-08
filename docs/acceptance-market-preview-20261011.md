# 一个真实 ETF 的研究预览验收

日期：2026-10-11。范围是 M1 日线观察，不是完整产品或正式模拟。

## 已实现与实测

- BaoStock 匿名核验 `XSHG:510300`：华泰柏瑞沪深300ETF，人民币、ETF 份额、不复权。
- 2026 全年日历 365 行/242 个交易日，与上交所休市公告逐日一致；当前历史为 2026-01-05～10-09，共 183 条日线。
- 独立后台采集身份与日历，保存不可变行情、输入快照及观察；HTTP 和浏览器只读已保存结果，不负责联网或调度。
- 真实最新收盘价 `4.385`；独立 Decimal 重算 MA5 `4.4078`、MA20 `4.54055`，判断“中性”。记录明确标为初始化，真实生成时间不回填为交易日。
- 两个独立 Worker 先后运行，行情/日历/快照成员/观察/业务任务数量不重复；关闭浏览器不影响后台扫描。
- 市场页与策略说明引用同一观察；报价、曲线、均线和判断绑定同一上下文。基金资料与分配未接入时明确说明，不显示演示记录或伪零值。

来源完成规则、使用边界及证据摘要见[来源审核](baostock-source-review.md)。实际备份恢复见[恢复验收](acceptance-market-recovery-20261011.md)：恢复到新库后 42 表和结构初始一致，40 个不可变触发器保留，源库指纹未变。

## 本机运行

按根目录 [README](../README.md) 安装依赖、配置本地 PostgreSQL 并显式初始化当前 `0017_comparison_reports` 结构。API 与后台使用同一数据库和开关：

```powershell
$env:LAICAI_MARKET_COLLECTION_ENABLED = '1'
# 在 backend/ 中，数据库连接只经环境变量提供
uv run uvicorn laicai.main:app --host 127.0.0.1 --port 8000
# 另一个终端，使用同样配置
uv run python -m laicai.worker --research-only
```

前端：`npm --prefix frontend run dev`；页面：`http://127.0.0.1:5173/?page=market`。

当前首屏显示核心行情和判断；搜索/自选及技术细节同页展开。真实只读 Playwright 验收覆盖 1440×900、1024×900、390×844，禁止浏览器写请求，检查真实报价、图表、观察依据、来源、后台状态和横向溢出。

![真实行情首屏](assets/m1-market-live-overview.png)

三视口整页截图：`assets/m1-market-live-desktop.png`、`assets/m1-market-live-tablet.png`、`assets/m1-market-live-mobile.png`。

## 验证入口与限制

`backend/tests/test_market_live.py` 使用 `LAICAI_MARKET_LIVE_E2E=1` 和独立的 `LAICAI_MARKET_LIVE_DATABASE_URL`；必须新建包含独立 `test` 段的专用库，不可指向日常数据。该真实源测试及恢复库重跑均通过。

只读页面验收：`LAICAI_M1_LIVE_E2E=1` 后运行 `npm --prefix frontend run test:e2e -- e2e/m1-market-live.spec.ts`，3 项通过。其他全量回归结果见[本轮清理验证](single-version-cleanup.md)，不把跳过的外部场景计作通过。

当前是周日启动后的自动初始化，尚未现场观察下一交易日正式窗口。日历仅审核至 2026 年末；元数据每 12 小时尝试刷新、36 小时过期即阻断新观察，已有历史可读。不保证来源永不修订或机器休眠期间运行。资料、分配、公司行动和执行规则未接通；日线批准不授予预测、回测或模拟交易资格，模拟后端保持拒绝启用。
