# 任务来源消费与同页历史验收

> 本文保留首版有限投递验收结果。后续复审将监测积压与来源读取失败拆为v2两轴；当前合同及新回归见[双轴验收](acceptance-monitor-delivery-axes-20261019.md)，不将本文旧报告追溯称为v2已验。

## 结论与范围

2026-10-19完成研究、注册观察、回测四张Run/Attempt表的有限投递与同页历史工程闭环。沿用原任务主体，不增加二级页面；转换、原故障、来源发生时间和平台收取时间常显，OLD/NEW、父身份和成果引用原地展开。

这是新自有TEST库和离线浏览器验收，不是日常上线、真实交易或持续五分钟送达证明。原保留/日常库及常驻服务未切换。完整金融/安全来源、持续运行和T19仍未完成。

## 实现与边界

- 正常迁移`0031_task_source_deliveries`新增不可变、逐来源唯一回执，和平台追加同事务；0030捕获合同不改。
- 消费先平台锁、后READ COMMITTED读取，无MAX水位或业务行锁，每批至多100。只按已有回执和本批前项重建同一行的前缀，不读可变Run/Attempt或未投递小号。
- 回执规范化指纹、合同、事件哈希和引用均核对；旧字节、ACK、固定平台水位和金融修订不改。身份漂移、同任务反序或断链明确失败，不静默跳过。
- 健康基线ignored；故障后的等待、取消、未核验成功和有依据恢复分开。恢复需已投递Run/Attempt成功配对与精确不可变产物；复用、样本不足、incomplete不假恢复，也不回放策略。
- 复用默认关闭的API监测器，先消费、再独立采样其他来源；三类任务整体退出采样及absence。采样在自己的快照再次检查pending，防止消费结束后的新提交被误报收齐。
- 新`platform-task-transition/v1`有独立解析/签名分支；知悉复制来源ID，不推进来源位置，missed历史标记不丢。前端不把succeeded、取消或空记录推断为当前健康。

详细合同见[任务来源事务记录](task-source-journal.md)。产物核验仅证明哈希及已捕获身份，不声称重建未捕获的完整原请求或授予金融许可。

## 实际验证

| 验证 | 结果 | 证据 |
| --- | --- | --- |
| 后端全部非integration | 7,373通过，1,224明确排除 | [JUnit](../artifacts/task-source-delivery-backend-final-v3-20261019.xml) |
| 新自有PostgreSQL | 8投递＋4捕获通过，43.47秒 | [JUnit](../artifacts/task-source-delivery-pg-final-v2-20261019.xml) |
| 前端全部单元 | 83文件、3,152通过 | [JUnit](../artifacts/task-source-delivery-frontend-final-20261019.xml) |
| 生产构建的离线浏览器 | 8通过，6.8秒，9张截图 | 下表与离线spec |
| 跨栈公开UI夹具 | 4历史页＋4时间线、38记录通过后端模型及finding语义 | [TEST JSON](../artifacts/task-transition-ui-fixtures-20261019.json) |
| 静态检查 | Ruff、24个相关Python文件格式、ESLint、Prettier、类型/构建及diff检查通过 | 实际终端记录 |

PG使用正常业务写者，不启动Worker或监听API；SQL检查禁止消费读取四张可变任务表、业务锁或业务写入。逐条limit1证明Run先成功时不能偷看尚未投递的Attempt成功。另覆盖双消费者、追加/回执后失败全回滚、真正提交后丢响应再重试、小号晚提交和批处理中提交、101条跨批、missed/ACK、旧采样成功/ACK后的补收、固定旧水位、真实只读HTTP分页和跨scope拒绝。

第8项实际调用生产`_publish`和MonitorRuntime的四个有限周期，包括consume返回无积压后正常writer提交新源的竞态：该轮未收齐、下轮消费后正常确认，旧回执和任务链不重复。不是常驻循环或持续运行验收。

每项新库正常迁移至0031；业务全表、结构组件和非平台序列前后核对。只清理本次新建且通过名称/OID/所有权标记复核的数据库，不FORCE、不禁用触发器。原源库未连接或升级；验收产物已检查无本机真实密码。

## 同页视觉与交互

离线配置无webServer。全部资产和显式GET由Playwright路由从本机构建/TEST夹具fulfill，不联网、不代理到旧服务，不是8037替代入口。覆盖同页明细、含ACK的24事件分页、403/404/坏200撤回、取消不当恢复；三宽无横向溢出或页面异常。九图已人工检查；移动端证据较长，使用自然下滚，不做二级页面。

| 视口 | 核心信息 | OLD/NEW展开 | 时间线 |
| --- | --- | --- | --- |
| 1440×900 | [截图](assets/task-transition-20261019-1440-summary.png) | [截图](assets/task-transition-20261019-1440-old-new.png) | [截图](assets/task-transition-20261019-1440-timeline.png) |
| 1024×768 | [截图](assets/task-transition-20261019-1024-summary.png) | [截图](assets/task-transition-20261019-1024-old-new.png) | [截图](assets/task-transition-20261019-1024-timeline.png) |
| 390×844 | [截图](assets/task-transition-20261019-390-summary.png) | [截图](assets/task-transition-20261019-390-old-new.png) | [截图](assets/task-transition-20261019-390-timeline.png) |

复验先`npm --prefix frontend run build`，再于`frontend/`运行`npx playwright test --config=playwright.task-transitions-offline.config.ts`。PG测试需使用backend README的明确隔离开关和私密逻辑管理目标，不把保留库URL填入测试。

## 修正记录与未完成项

- 非集成首次完整运行的13项旧测试仍试图为journal-owned任务追加absence；改用仍归采样的确认任务保留原通用链回归，并新增三类所有权拒绝断言。中间失败报告保留，不把它当通过。
- 原取消测试替身未隔离新增消费入口，首轮测试停滞；仅停止经命令身份核对的自有pytest进程，补替身隔离及有限超时。不是服务修复。
- 0031回执FK使裸TRUNCATE来源表先被`0A000`拒绝。最终同时断言精确FK错误和显式两表TRUNCATE被原不可变触发器`P0001`拒绝，未改0030/0031保护。
- 复审发现并补回归修复消费→采样间新提交竞态；没有以之前的has_more覆盖更新的采样快照。
- UI夹具原把失败原因留在成功行，已改成正常后续原因/尝试编号；真实后端恢复证明仍由独立PG验证，UI夹具不冒充证明。

后端仍有两项现有FastAPI/Starlette弃用警告。主构建`index-5OB-a-ll.js`为869.63kB（gzip247.05kB），大于500kB提示仍在，不宣称性能达标。没有回填接入前历史或尚未创建Run的注册阻断；金融job、完整安全事件、真实连续后台和五分钟可见性仍待验。
