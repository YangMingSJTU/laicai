# 官方报告期基金资料

这是市场页的独立只读资料能力，不是实时行情、策略输入、账户估值或公司行动凭据。目前只支持`XSHG:510300`的已审核2026H1官方中期报告，不提供个股PE、股息率或基金TTM分配率。

## 资料与时间口径

`fund-profile/v1`批次保存基金全称、管理/托管人、业绩比较基准、成立/上市日期、期末净资产/份额/单位净值，以及报告期管理/托管年费率。金额单位为人民币元，份额单位为份，费率为十进制比例字符串，例如`0.0015`表示`0.15%/年`。

`report`独立保存报告起止、公告日、实际获取UTC时间、PDF地址/哈希和物理依据页码。公告只有日期，不虚构精确发布时间。财务资料未经审计；`fee_effective_from=null`，不把报告期费率称为现行费率，也不把报告单位净值当交易价格。完整字段及边界见[批次类型](../backend/src/laicai/market/profile_contract.py)和[来源审核](sse-fund-profile-source-review-20261019.md)。

## 保存与读取

正常迁移`0032_fund_profiles`新增`fund_profile_snapshots`。发布与profile展示能力同事务，相同批次幂等；重收报告可追加带新获取时间的快照，旧快照不覆盖。禁止UPDATE/DELETE/TRUNCATE及有历史降级。不得改变其他能力、验证状态、策略、账户或金融修订，显式停用不会被发布重新开启。

唯一入口仍是`GET /api/v1/instruments/XSHG:510300/profile`，不接受查询参数，也不新增旧版兼容入口。结构预检之后使用单一RR/READ ONLY事务和普通SELECT，核对实际库名与连接配置、规范品种、快照内容及指纹；不联网、不创建任务、不锁业务行。最新快照核验失败返回503，不退到旧的好快照。

成功沿用Section外形：`instrument_id,data_mode,quality,items,summary,next_cursor,as_of`。`data_mode=real`、`items=[]`、`next_cursor=null`、`as_of=report.period_end`，`summary`为完整批次加`snapshot_id`，quality固定为`partial/FUND_REPORTED_PROFILE`及受控说明。无快照为`unavailable`、summary/as_of均null，原因`PROFILE_NOT_COLLECTED`。仅行情/研究停用不挡资料，profile停用403；未知主体404、额外或重复参数422、存储故障503，均no-store。

## 页面与采集

报价辅助区有资料时以带报告期末日期的净资产替换开盘一项，仍最多4项，开盘保留在日线明细。下方资料卡常显报告期净资产及费率，原地展开其余字段和来源；两处共用一个query，撤权/坏响应同步清空，普通503保留带日期可信快照并注明刷新未完成。没有行情也能独立阅读。来源仅提供上交所首页文本链接，PDF地址只是证据文本。

有限采集由显式命令执行，HTTP刷新只重读本地快照：

```powershell
# 先确认配置的是已批准、结构为0032的目标数据库；不要用此命令迁移原库。
$env:LAICAI_FUND_PROFILES_ENABLED = '1'
uv run --project backend python -m laicai.market.profile_collection --once
```

默认关闭，不接受外部URL、证券或区间参数。采集失败不发布新快照；CLI使用受控日志，连接关闭失败也非零退出。同一开关现也接入Worker独立资料扫描、退避与完整12项状态，见[自动核查合同](fund-profile-refresh.md)。有限CLI是显式重收，自动扫描仅在完整资料变化时追加快照；相同报告只前进独立核查时间。原库升级、持续运行、正式模拟与完整个股资料仍单独验收；最初资料闭环证据见[有限验收](acceptance-fund-profiles-20261019.md)。
