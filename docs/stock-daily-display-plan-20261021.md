# 个股真实日线与同页走势

状态：有限单元已通过[验收](acceptance-stock-daily-display-20261021.md)。现有`XSHG:600519`已扩为独立盘后日线、量额和同页走势图；不是新增目录、研究、预测或模拟权限。正常有限采集入口先交付，自动刷新后续接线；不改日常0033及已加载进程。

## 方案取舍

| 方案            | 可行性                 | 实施效率                 | 当前约束兼容                | 架构                                | 风险                            |
| --------------- | ---------------------- | ------------------------ | --------------------------- | ----------------------------------- | ------------------------------- |
| 扩ETF发布链     | 可行但须拆研究         | 复用界面较快，底层改动大 | 会牵动来源许可及Observation | 报价和研究继续耦合                  | 旧快照靠Observation封口，不采用 |
| 独立stock展示链 | 固定一个已登记股票可控 | 新增两表及少量模块       | 不改ETF、金融或七来源资料   | 独立不可变fact／receipt，复用纯图表 | 增加正常迁移和严格DTO；采用     |

推荐第二条。共享日期／Decimal等纯工具与BaoStock本机串行锁，不复制ETF许可、伪造Observation或放宽旧ETF child。源审核仅个人本地盘后展示，免费接口不代表公开再分发／金融用途许可。

## 数据与运行

固定`sh.600519/type=1/status=1`，独立来源`baostock-600519-daily-display/v1`、不复权、CNY、股及人民币元。新增固定子进程获取身份、完整已审2026日历及2026-01-05至最近已完成日线；保留`preclose`和`tradestatus`。日K按17:30完成规则，不推实时价或总收益。严格核完整交易日成员、排序、原行摘要和停牌语义，不补缺日、不以旧资料报价补历史。

原始收集合同`stock-daily-collection/v1`九字段：contract、instrument_id、source_id、review_hash、started_at、completed_at、request、metadata、rows。request只含start_date/end_date；metadata只含basic/calendar；rows固定date/code/open/high/low/close/preclose/volume/amount/adjustflag/tradestatus。日期由实际开始时钟决定，收取时点不当成上游发布时间；导入和普通测试不联网。

新增正常`0040_stock_daily_display`，两张不可变JSON事实／收据表，逐品种锁、确定内容ID及独立ordinal，无财务表或13/v3扫描变更。事实内容合同`stock-daily-display/v1`保留source_id、source_review_hash、normalization_version、price_basis、currency、volume_unit、identity、range、calendar及rows；实际采集和登记时间在不可变表元数据／收据独立保留。同内容可复用原事实，新收取另记收据；不改旧时间。

## 读取与页面

独立`GET /api/v1/instruments/XSHG:600519/stock-daily`，正常head健康检查，单RR/read-only且禁止flush；读最新收据并完整重验原收集与事实，不回退坏最新。固定上下文可同时传snapshot_id／receipt_id，不允许只传其一或错绑定。GET不排队、不联网。

读合同`stock-daily-read/v1`六字段：contract、instrument_id、availability、reason_code、snapshot、receipt；not_collected两对象为空，ready含完整一致快照。snapshot为id／started_at／completed_at／recorded_at／fact；receipt为id／ordinal／snapshot_id／started_at／completed_at／recorded_at／evidence_digest。禁止把配置目标、source hash或ready当权限凭证。

股票仍进入StockMarket，独立daily hook与严格decoder，不扩ETF Overview。主价和图表同一事实，1/3/6月与1年仅切换已读取固定样本；无MA、策略或预测请求。资料失败不拖垮已授权日线；日线失败不清公司资料。较昨收以来源preclose计算，非收益；停牌明确标记。PE/PB、分红各保原日期，换手率百分数与成交额元绝不混用。来源／完整指纹原地展开，缺失不填零。

## 完成证据

覆盖源身份／单位／停牌／缺口、内容修订与A→B→A、收据幂等与并发、双锚／坏最新拒绝、纯读零持久变更、独立门禁／迟到撤旧、实际DTO跨栈及四宽真实页面。有限真实源失败如实留档，不用合成成功替代。只清本轮新自有TEST资源；保留所有权／退出未知结果，不强制断连。当前金融／ETF事实不改，日常切换和T24总体仍独立待验。

- [x] 当前0040迁移、严格合同、有界源、不可变存储及纯读API。
- [x] 同页报价/走势图、独立资料日期、局部故障及窄屏完整金额。
- [x] 五项新PG、最终实际190行→正常API→四宽构建；八张真实viewport已查看，十五个新库及临时API/会话已清理。
- [ ] 独立自动核查与同页状态、正常到期/重启保持/故障恢复。
- [ ] 当前版本日常切换及多日运行；不自动升级原库，不部署。
