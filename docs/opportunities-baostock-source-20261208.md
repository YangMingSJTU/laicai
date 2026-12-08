# 股票机会：BaoStock 日线接入说明

本次在独立 `stock-opportunities` worktree 实现真实数据导入适配器，没有修改 D 生产运行目录、现有筛选引擎、旧数据库迁移或行情 relay。此文记录来源、实际取得的数据和边界；正式服务及公网是否已更新，以另行部署验收为准。

## 数据范围与依据

- 来源固定为 `baostock-stock-opportunities-v1`，使用锁定的 BaoStock 0.9.4 匿名公共接口。
- 股票池使用 `query_sz50_stocks(date=as_of)` 实际返回的上证50成分股，恰好50只。它是限定池内筛选，不是全 A 股排名，也不是按最新成交额选出的全市场前50只。
- 每只股票通过带确切代码的 `query_stock_basic` 核实证券名称、类型、上市状态、真实上市日期及退市日期。不能用代码外观推断股票类型或虚构上市日期。
- `query_all_stock(day=as_of)` 提供该已完成交易日的交易状态，与日线 `tradestatus` 交叉核对；日线 `isST` 提供当日 ST 标记。SDK 没有 `query_st_stock` 方法。
- 日线只取最近61个真实交易日的 `close,amount,adjustflag,tradestatus,isST` 及日期、证券代码。不复权，成交额单位为人民币元，保留来源十进制字符串。
- 日历来自 `query_trade_dates` 的每个自然日标记，要求区间完整且标记为0或1，不以工作日推算交易日。15:00收盘时点依据交易所交易时段；按 BaoStock 文档的17:30日线发布时间设置准入门禁。

官方依据：[证券基本资料](https://www.baostock.com/mainContent?file=stockBasic.md)、[证券元信息与日历](https://www.baostock.com/mainContent?file=StockBasicInfoAPI.md)、[K线字段](https://www.baostock.com/mainContent?file=stockKData.md)、[平台与更新时间](https://www.baostock.com/mainContent?file=home.md)、[上交所2026年交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)。官方 Markdown 原件通过 `/helpdocs/api/markdown/…` 的 POST 接口实际取得，原 URI、方法、接收时钟、长度及 SHA 均已保留。

成分信息按周更新。不能要求 `updateDate == as_of`，也不能把旧成员快照改标为今日。最终实现要求50行属于同一真实成员日期，日期不晚于行情日且最多相差14个自然日，超出就关闭；这是保守技术上限。`universe_version` 使用 `members-<实际日期>`，日线及风险的 `as_of` 仍为实际行情日。2026-12-04的独立真实查询返回50行、成员日期2026-11-30，已证明非周一场景需要这种区分。

## 风险与时钟语义

`risk_warning` 仅对应来源已完成日线的 ST 标记，不代表已排除所有经营、财务、估值、监管或行业风险。`suspended` 仅对应该交易日日线与证券列表一致的交易状态，不代表下一交易日或盘中没有新停牌公告。缺标记、冲突或缺最新日线保留未知，交由既有引擎排除，不能填 `false`。

来源没有每根日线的实际发布时刻。`completed_at` 与 `received_at` 都保留实际首次收到完整日线的 UTC 时刻，表示“当时已确认该日线完整”，不把15:00或17:30伪造为源事件时钟。`cutoff` 固定于本次原始收集结束，离线重放和页面读取不能续时。15:00至17:30尚未达到文档发布门禁时，或收集跨过新的收盘导致原行情日不再成立时，关闭本批。

日线筛选得到的是原规则的技术候选，最多展示5只；它不是校准胜率、买入承诺、仓位建议或自动下单。当前入场条件仍须由既有五分钟监控报价单独准入，历史参考价和日线收盘价不能充当当前报价。

## 接口与运行边界

```python
from laicai.market.opportunities_baostock import collect, normalize

result = collect(new_output_directory, reviewed_review_id)
# status: collected | unavailable
# snapshot_path 仅成功时非空；manifest_path 始终指向本次原件清单。
```

```powershell
backend/.venv/Scripts/python.exe -m laicai.market.opportunities_baostock_cli `
  --output <尚不存在的新目录> --review-id <已独立审查的review_id> --run
```

缺少 `--run` 时 CLI 为 inert，不发请求。适配器本身没有定时器、不导入 store、不注册用途审查、不创建推荐记录；父运行时负责每日调度及持久尝试身份。原始收集由 `normalize(raw, review_id)` 纯函数重放为既有 `opportunities-input/v1`，无需再请求来源。

一次收集为顺序103次小查询：日历、成员池、证券状态，加50次带代码的基本资料、50次日线；查询间隔1秒。SDK在独立匿名子进程运行，套接字5秒、单查询30秒、总收集180秒，父进程185秒硬边界，源帧、解压、行数和文件体积有上限。EOF立即失败。超时仅可终止并回收本次原 `Popen` 所持有的临时 SDK 进程，不操作已有 API、PG、relay、Task 或其他进程；这不算业务正常排空。父业务正常关闭必须等待本次调用结束。

输入、SDK字段和行、原接收时钟、子进程退出、原始字节 SHA 与规范化快照分别保留。任何失败都没有可导入的 `snapshot.json`，不会用前次成功冒充本次新数据。GET机会接口继续只读，不触发此适配器。

## 实际结果与失败记录

2026-12-08实际收集开始于03:57:22.617185Z，结束于03:59:45.686854Z，耗时143.069669秒；原 SDK 子进程与原外层工具均退出0。103个查询全部成功，取得2026-12-07的50只真实证券、每只61根日线、全部真实上市日期。该日源数据50只均为非ST、正常交易；这不证明盘中新公告或未来状态。

对原实际数据做一次未注册、非公开的纯内存计算，覆盖50、可计算50、规则合格18、资料不足0、排除32，最终截取5只。该计算没有写 approved review 或业务 store，不作为已发布推荐或当前入场资格证明。后续独立用途审查及正式导入可复用原 raw，并保持原时钟和哈希。

需保留的独立失败：首次全量 `query_stock_basic()` 在既定5秒预算下返回SDK错误10002007，无快照；随后改为池内逐代码查询，原期限没有增大。一次并行纯测试撞到了真实收集持有的全局来源锁，测试失败原件保留；隔离其 TEST 锁后31项专项通过。原首次 `updateDate == as_of` 只覆盖当日恰为周一的实链，已通过上述真实非周一小查询和边界回归修正，旧快照不改写。

原件位于本 worktree：

- `.local/opportunities-baostock-probe-20261208/00b0e0826f874bc9a40773ee7600ea37/`：官方文档及有限查询原件；`docs.json`、补充 agreement/stock-basic receipt、`membership-weekly.json`。
- `.local/opportunities-baostock-full-20261208/first-real-collection-275d753c/`：首次关闭失败。
- `.local/opportunities-baostock-full-20261208/second-scoped-collection-b47ecd19/`：成功 raw、103份查询、原规范化快照、manifest、独立汇总、未注册计算和最终 `source-freeze-v2.json`。

完整 raw 的 SHA256 为 `e4631fe6502a382c1d59e73d223b32a0d6473c0c9e6ba631cc6d001f24eaf176`；最终四文件冻结清单 SHA256 为 `fdeae2f2c62207188c936221ca3bc84d5ecfaad3b05bede5b5487011f68b15d9`。

## 使用范围仍须独立审查

免费、免注册及本次连通不等于公开传播授权。[当前官方免责声明](https://www.baostock.com/articleMall/api/contract?contract_status=1&contract_type=5)包含网站内容复制、传播及商业使用限制；[服务协议](https://www.baostock.com/articleMall/api/contract?contract_status=1&contract_type=1)的范围也不能自动解释为衍生选股内容的公开许可。适配器清单固定记录 `source_permission_verified: false`，不会继承旧ETF研究或600519展示权限。是否具备新用途，须由独立审查记录明确说明依据与未核实之处，不能把操作者自填记录描述为供应方授权。

本次不证明多日稳定、真实交易收益、盘中 ST/停牌公告覆盖、全市场筛选或公开部署已完成。
