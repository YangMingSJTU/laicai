# 官方基金资料有限闭环验收

## 结论

2026-10-19完成T24的ETF报告资料子项：真实官方文档有限采集、独立不可变快照、原profile GET、生产前端解析、顶部带日期净资产及同页资料展开。不是演示数据补齐资料，也不是实时规模、现行费率或完整个股能力。

采用后台有限采集加本地快照，不在页面刷新时请求外部网站；新迁移0032仅加资料表。没有新依赖、金融冻结源码改动、账户重标、原库升级或监听服务/Worker启动。T24总项、自动刷新、真实金融许可和全产品交付仍未完成。

## 实际验证

| 验证 | 结果 | 证据 |
| --- | --- | --- |
| 真实官方来源 | `collect_bounded`最终1通过，3.63秒 | [JUnit](../artifacts/fund-profile-source-live-final-20261019.xml) |
| 后端全部非integration | 7,649通过，1,236明确排除，49.19秒 | [JUnit](../artifacts/fund-profiles-backend-final-v3-20261019.xml) |
| 资料/结构专项与CLI安全 | 82专项、15CLI；均包含于全量 | [资料](../artifacts/fund-profiles-storage-routes-unit-20261019.xml)、[CLI](../artifacts/fund-profile-cli-safe-20261019.xml) |
| 新自有PostgreSQL/HTTP | 4资料＋4策略选择＋4捕获＋8投递＋3监测，共23通过，90.90秒 | [JUnit](../artifacts/fund-profiles-owned-pg-final-20261019.xml) |
| 十进制修复后资料PG重验 | 同4项通过，14.57秒，不与上项重复计数 | [JUnit](../artifacts/fund-profiles-decimal-owned-pg-20261019.xml) |
| 前端全部 | 90文件、3,377通过，无跳过，25.46秒 | [JUnit](../artifacts/fund-profiles-frontend-final-v3-20261019.xml) |
| 专用离线浏览器 | 11通过，含三宽资料/依据与报价布局 | [JUnit](../artifacts/fund-profiles-offline-20261019.xml) |
| 浏览器回归 | 7策略选择＋13监测＋8来源历史，共28通过 | [策略](../artifacts/fund-profiles-market-strategy-regression-20261019.xml)、[监测](../artifacts/fund-profiles-monitor-regression-20261019.xml)、[来源](../artifacts/fund-profiles-task-regression-20261019.xml) |

前端全量显式开启两个跨栈开关。资料测试读取上述十进制修复后PG报告的4条公开HTTP响应（1空、3有资料），使用生产解析器逐份验证；首份有资料响应与[真实采集批次](../artifacts/fund-profile-source-live-v3-20261019.xml)逐字段一致，其他两份仅代表正常较晚收取时间，未伪称重新联网。每个snapshot_id独立重算一致。另保留20份既有市场策略真实DTO解析，不把不同测试夹具当成接口接线证明。离线浏览器保留读取初次实际PG响应，原值及指纹未改变。

Ruff、486个Python文件格式、ESLint、Prettier、TypeScript及生产构建通过。最终入口`index-D_lqxTlM.js`916,983字节，超过500kB警告仍在，不声称性能达标。非integration与最终资料PG均保留两项框架弃用警告；早期23PG报告还含负载反例的Pydantic序列化警告，未抑制或改写旧报告。

最后发现五类支持的极小数会输出`1E-8`，与前端普通十进制字符串合同不一致。五项先红后绿，批次JSON现在统一`format(..., 'f')`，旁路构造的非Decimal值拒绝。真实报告原值与指纹不变；106项聚焦、全量及实际资料PG均已重验。

## 来源与显示语义

真实来源为上交所2026H1中期报告；原PDF67页、2,322,659字节。root已提取并渲染核对物理第5/6/30页，原文与三张渲染保存在本机忽略的验证产物，不作为产品再分发文件。具体字段、文件哈希、审核区间及使用边界见[来源审核](sse-fund-profile-source-review-20261019.md)。

资料as_of是报告期末，公告日与实际获取UTC时间独立。年费率为比例字符串；生效日未知保留null，不把报告净值混入报价/账户净值，不用分配公告推导完整TTM。无行情或研究停用仍可读资料，但资料成功不提升行情、研究或模拟许可。

候选先按同证券全部报告确定最新，再核验唯一模板。新季度、缩写、更正或同日多报告不能被预过滤掉以借用旧H1；未知单位、重复金额、报告/单位净值矛盾整批拒绝。输入/解压/页面/文本有限，单清洁子进程50秒硬总限时，拒绝重定向，不继承数据库凭据，不放宽旧分配解析器边界。

## 数据库与运行隔离

仅使用双显式开关、私有逻辑admin目标及已审查所有权工具创建的新随机TEST库，正常迁移至0032并正常清理。原0028保留/日常库不在连接或升级目标中；不强制终止连接、不修改旧基线或绕过不可变触发器。

4项资料PG覆盖：实际采集批次经有限collector编排正常发布；失败来源不发布、撤回后在外部调用前拒绝；同事务回滚、相同批次幂等、后续收取追加而非覆盖；实际UPDATE/DELETE/TRUNCATE和有历史降级保护；无行情/账户且研究停用时原GET可读；显式恢复之前不能借新发布重开展示；待写ORM对象不能在读取时自动flush。

实际GET核对RR/READ ONLY、普通SELECT、无业务锁/外网，且每次前后全库指纹一致。SQL只能读取自身快照、身份与结构健康元数据，不读取价格、策略或金融表。新capability仅更新profile，验证状态及其他能力不变。23项中的既有非空账户/报告与任务转换回归也在当前0032新库通过；不是持续Worker或原库切换证据。

CLI依赖在安全日志配置之后加载，失败输出静态JSON且不回显参数/异常。实际SQLAlchemy QueuePool吞掉close异常的两种logger路径已复现并修复：仅清理阶段用不格式化记录的临时见证器确认错误，最终非零退出，原canary和连接repr不进stderr；未把“dispose没抛出”当作关闭成功。

## 页面与视觉

顶部净资产与同页资料卡共用一个读取及撤回边界，不增加第五项报价辅助指标；开盘仍在日线明细。只读报告期、年费率及关键数值先显示，管理/托管人、基准、成立/上市日、完整金额与长指纹原地展开。上交所仅首页文本链接，PDF地址为证据文本。

浏览器完全使用生产dist和封闭资源/API路由，无监听服务器或网络回退。资料响应直接来自真实PG采样，报告日期与字段未改。503两处保留带时点快照，403/404/坏200两处撤回；只一次GET，其他API调用、固定MA及未选实验URL保持。无行情时资料也独立可用。

9张最终图片由独立UI审查逐张实际查看，root另核3张；字节哈希核对后保存。前三组的core/details为无行情页面＋真实资料响应；synthetic-quote仅为报价布局测试，页面标题和说明均显眼标明“工程夹具·行情合成”，不是真实价格或研究现场验收。

- 桌面：[资料](assets/fund-profiles-20261019-1440-core.png)、[依据](assets/fund-profiles-20261019-1440-details.png)、[合成报价布局](assets/fund-profiles-20261019-1440-synthetic-quote.png)。
- 中屏：[资料](assets/fund-profiles-20261019-1024-core.png)、[依据](assets/fund-profiles-20261019-1024-details.png)、[合成报价布局](assets/fund-profiles-20261019-1024-synthetic-quote.png)。
- 手机：[资料](assets/fund-profiles-20261019-390-core.png)、[依据](assets/fund-profiles-20261019-390-details.png)、[合成报价布局](assets/fund-profiles-20261019-390-synthetic-quote.png)。

未见横向溢出、长URL/哈希裁切或按钮遮挡。初始合成报价夹具缺身份/上下文配对被生产解析器正确拒绝，只修夹具未放宽解析。ETF空态改用“近12个月现金分配率”，全量首次仅因旧文字断言失败，精确更新后重跑通过。来源首次Windows子进程编码失败、重复金额反例及缩写报告回退均保留失败证据并加回归，不以夹具成功替代真实来源成功。

## 下一步

有限命令尚未接单一Worker定时刷新，不能借旧11项扫描声称覆盖。后续需独立开关、退避和真实下一模板/报告期审核；个股真实身份/单位、公司资料/PE及完整股息率覆盖另做。当前仅PostgreSQL监听15432，8000/8037/5173无常驻应用；原库数据保留方式待用户选择，服务、正式窗口和全产品验收仍未完成。
