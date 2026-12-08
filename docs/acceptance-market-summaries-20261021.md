# MKT-03A 列表报价摘要验收

## 结论与边界

当前 `0040_stock_daily_display` 的列表报价有限单元通过：同页目录行常显价格、涨跌、单位、数据日和质量，完整比较基准与来源原地展开；目录、自选及详情保持独立。新增一个有界只读接口，无迁移、依赖、来源适配或金融许可变化。[接口合同](market-summaries.md)与[实施方案](market-list-summaries-plan-20261021.md)说明两类价格口径。

MKT-03B 注册发布数量／固定 MA 标记仍未实现，完整 MKT-03 不勾选。没有切换日常 0033 或重载其 API／Worker；不据此证明持续采集、自然到期、多日恢复、性能目标或真实模拟可用。

## 离线与全量回归

- 后端新合同／读取／路由及兼容组合：257 passed、1 deselected，见 `artifacts/market-summaries-backend-offline-final2-20261021.xml`。更早 256 项结果保留原范围，不叠加。
- 后端非 integration 全量快照：16,457 passed、1,402 deselected，489.58s，见 `artifacts/market-summaries-backend-full-first-20261021.xml`；它在后加 live companion 的 18 项纯校验前收集。后者单独 18 passed、真实资源项默认 skipped，见 `market-summaries-live-companion-offline-final-20261021.xml`；主代理随后按非integration复跑18 passed／1 deselected，见 `market-summaries-live-companion-root-final-20261021.xml`，不冒称同一轮全量。
- 前端合同／精度／生命周期／组件新增 119 项；连同既有 App 与目录回归共 141 passed，见 `artifacts/market-summaries-ui-contract-final-20261021.xml`。首轮有 1 项测试准备仍用旧目录名称，修正仅该夹具身份后通过；首失败 XML 保留。
- 前端全量 4,936 passed、12 条件 skipped，187.08s，见 `artifacts/market-summaries-frontend-full-first-20261021.xml`。生产 build、ESLint、相关 Ruff／格式／严格 TypeScript 检查通过。主 JS 976.44kB 的构建警告仍存在，不以请求减少宣称首屏或 P95 达标。

## 实际 PostgreSQL 与离线构建页面

六个新自有随机 TEST 库按正常迁移建至 0040；实际 TestClient HTTP 共 6 passed，见 `artifacts/market-summaries-http-pg-first-20261021.xml`。覆盖未注册／未采集、合法报价但 MA 样本不足、单根无比较、来源 preclose、未来坏新头、身份错误、逐项撤权和非法查询。每次 GET 的 62 表／91 保护触发器／13 序列完整指纹保持，只读 SQL 与 12 份原响应留证。

该批 ETF 是显式 TEST 配置，股票是合成显示事实；这是实际 PG／HTTP，不是上游成功或 normal main 服务联验。

实际 dist 的四宽离线页面全部通过：1440／1024／390／305，零重试。旧轮目录 `artifacts/market-summaries-built-20261021T051813Z-12ce754aba0d4d388d6afb901f815d9e` 保留原 proof：其 hidden 标签误含返回读，但执行时已分别断言隐藏不增和返回 +1。

仅修测试阶段标签并追加空数组断言后，另轮 `artifacts/market-summaries-built-phase-20261021T053014Z-6b6174ba63aa4374abed2ffade3a018f` 再次 4 passed、24.41s；四 proof 均 hidden=0、returned=1。验证 200→503 原值未核→403 撤下→503 不复活→200 恢复，同页筛选／展开／原 DOM 保持。此处为合成 DTO 与测试时钟快进 65 秒，不是自然 TTL 等待。

16 张离线图已核：新旧 14 张字节相同，两张变化图另行目视；极大价格保留全字符，在窄列自然换行，未截断或横溢。44px 星标与选择按钮独立。305 是工程视口，不冒充真实 320 经典滚动条现场；不声称手机两条记录都在首屏。

## 真实来源 → 正常 API → 列表

`artifacts/market-summaries-normal-live-first-20261021.xml`：真实流程 1 passed、79.15s，内部原日线四浏览器项目和新列表四项目分别全部通过、零重试。原链路不被替换：正常 `--once --research-only` Worker 首采后，另一个正常 Worker 未到期重启；正常启动脚本运行 8045，再读实际公共接口与构建页面。

独立目录：`artifacts/stock-daily-live-20261021T053110Z-ed8435a29c974772b91633bc46fb7629`。原 `receipt.json` 仍是 `stock-daily-live-acceptance/v2`；新 `market-summaries-receipt.json` 为独立合同，仅在原流程成功清理后通过，不改标原证据。

正常来源取得 190 行，最新数据日 `2026-10-20`：收盘 `1331.88`、来源 preclose `1324.97`、差值 `6.91`、涨幅 `0.52%`。这是该次盘后事实，不是实时市价或收益。列表实际 snapshot、receipt、ordinal=1 和行 hash 与独立日线一致；原整批完成 `05:31:17.329734Z`、登记 `05:31:17.400774Z` 保留，不用 HTTP 检查时间替换。ETF 未开启采集，诚实显示 `not_collected`，不填演示价格。

新列表四项目记录真实 GET 的原始 bytes／base64／SHA／时窗，绑定 summary、daily、catalog、runtime；不拦截造响应、不改时钟。折叠 0 次摘要、展开 1 次、搜索后仍 1 次；实际静态资产与冻结 dist 匹配。8 张新列表图逐张目视：主次清楚、来源同页展开、完整金额／单位／日期可读、无横溢。原日线四项目作为真实回归另留原证明，不与新项目合并冒称八种布局。

## 清理与后续

测试流程确认独占 API 精确句柄退出、两组浏览器及 Worker Job 后代清空；停止后 API／浏览器阶段 62 表、结构、保护与序列指纹全等。唯一 live 库 `laicai_test_process_eff4d2bc68954e3dbbe95f376a2f7bd5`、OID `1165035` 已由自身 lease 清理；六个 PG 库亦由各自 lease 清理。未知结果仍保库，不强制删除。

生产实现、原字节／资产及清理的独立复核见 `artifacts/market-summaries-independent-review-20261021.md`。其真实链路补充节已独立重演原 collection 的 admit／完整事实及三摘要，核对20份原始公共HTTP、四列表proof、8 PNG及全量前后指纹；63份原工件复核前后hash不变。`05:36:24.712436Z` 只读确认上述 live 库名／OID均无登记、会话0、8045无监听及两Worker／API原进程已退；日常六进程精确创建时点与可执行文件逐值保持。不把自然变化的日常整库摘要称不变。

下一项是独立分析摘要：注册发布按精确非归档版本计数，固定 MA 使用当前观察自身状态／日期，不回退旧好判断；分析读取失败不得撤掉独立报价。无需新增通用调度或长期验收服务。
