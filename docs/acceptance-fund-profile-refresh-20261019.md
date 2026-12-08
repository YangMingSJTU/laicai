# 基金资料自动核查工程验收 · 2026-10-19

## 结果与范围

独立`fund_profiles`扫描、有限退避、同报告去重、只读状态和同页展示已接通并完成有限工程验收。采用既有单Worker的独立扫描，而不是合并分配公告或新增服务；默认关闭。结构保持0032，无新依赖、金融源码修改、原库升级或常驻应用启动。

这是工程能力验收，不是持续自动更新交付。真实官方来源与注入采集故障/时间的隔离数据库用例分别记录。详细契约、重启和操作方式见[合同](fund-profile-refresh.md)。

## 实际执行

| 验证 | 结果 | 证据 |
| --- | --- | --- |
| 当前官方来源 | 1通过，3.51秒；无数据库 | [JUnit](../artifacts/profile-refresh-source-live-20261019.xml) |
| 后端全部非integration | 7,820通过，1,250明确排除，64.56秒 | [JUnit](../artifacts/profile-refresh-backend-final-20261019.xml) |
| 前端全部 | 93文件、3,477通过，无跳过，26.28秒 | [JUnit](../artifacts/profile-refresh-frontend-final-v2-20261019.xml) |
| 新自有PG资料核查 | 14通过，41.16秒 | [JUnit](../artifacts/profile-refresh-owned-pg-final-20261019.xml) |
| 并发收取时间强化复跑 | 2通过，12排除，7.08秒；与14项重叠 | [JUnit](../artifacts/profile-refresh-publisher-race-20261019.xml) |
| 原资料/策略/捕获/投递PG | 20通过；另1个保留库监测测试未开启、明确跳过 | [JUnit](../artifacts/profile-refresh-owned-pg-regression-20261019.xml) |
| 当前提交/锁清理及监测双轴PG | 11通过，6排除；其中8是新14项的重跑，3是旧监测回归 | [JUnit](../artifacts/profile-refresh-commit-monitor-regression-20261019.xml) |
| 新离线浏览器 | 8通过，三视口6图 | [JUnit](../artifacts/profile-refresh-offline-20261019.xml) |
| 原资料浏览器 | 11通过 | [JUnit](../artifacts/profile-refresh-profile-regression-20261019.xml) |
| 主策略/监测/投递浏览器 | 7＋13＋8通过 | [策略](../artifacts/profile-refresh-market-regression-20261019.xml)、[监测](../artifacts/profile-refresh-monitor-regression-20261019.xml)、[投递](../artifacts/profile-refresh-task-regression-20261019.xml) |

37个不同的自有PG用例通过，复跑不重复相加；未开启的保留库监测用例不计通过，也未为它打开原库。后端PG/ASGI报告仍有两条框架弃用警告。Ruff、492文件格式、ESLint/Prettier、tsc/Vite及Compose静态配置检查通过；没有运行Compose容器。最终页面主包`index-N9FHpn-y.js`约926.60kB，超过500kB的构建警告保留，不声称性能已验收。最后仅修正关闭配置/封顶`6+`文案并增加1个回归；新8项及原资料11项浏览器在最终构建再次通过，另外28项在此前同逻辑构建通过，不冒称它们也在最终文案构建重新运行。

## 数据与端到端边界

- 当前真实来源检查仍返回已审核的510300 2026H1报告，文件指纹与[原来源审核](sse-fund-profile-source-review-20261019.md)相同。新检查的实际获取时间不等于页面固定快照时点，也不证明下一报告模板已支持。
- 隔离PG输入复用`fund-profile-source-live-v3-20261019.xml`的真实报告事实；为了验证退避、逆序、失败和重启，尝试/新receipt采用明确注入的工程时间，不能声称每条receipt都是新联网收取。
- 8份实际公开刷新DTO涵盖未记录、过期发布/未变/失败、关闭、当前成功计划、失败退避及进行中。后3类用真实HTTP墙钟读取，但collector是受控注入。生产前端严格解析全部8份，不替换字段或放宽时序。
- 额外实际`WorkerPresence`与`WorkerScans`进程内单周期调用资料扫描，写入12项完整v2记录，并生成扫描引用。跨栈验证生产扫描解析及`validScanEvidence`和精确来源hash；没有宣称该Finding已写入完整异常事件链，或真正Worker进程已持续运行。
- 所有PG仅创建、正常迁移和清理带所有权标记的新随机TEST库。GET在RR/READ ONLY下逐次核对全库指纹；资料写只影响自身快照、profile能力和平台运行元数据，不改账户、金融revision或固定导出。12份主要报告通过实际本机私密凭据扫描。

## 关键故障与修复

并发扫描只调用一次collector，联网期间持锁连接为`idle`且无事务；busy和未到期不推进成功时间。尝试计划先提交，异常、中断、重启与有界退避不紧循环；初次进行中失败数为0。原物理会话/锁丢失、未知获取结果、释放/清理失败均丢弃连接，不泄漏驱动诊断，28个独立锁单元测试通过。

完成状态与快照同事务；模拟服务器已提交但客户端丢失ACK后，仍保留已提交成功，不能追加失败或重复快照。完成写入失败回滚快照/能力。网络期间撤回展示后不发布、不重新开启。相同报告只更新核查时间；不同内容的旧receipt拒绝。并发有限发布使用“源完成较早、事务完成较晚”的分阶段时钟，防止旧完成时间让成功GET变成503。

刷新GET的403联动取消并撤下顶部净资产与报告，旧在途200不能重填；404/坏200只撤核查状态，503保留带日期报告但不显示核查成功。状态按单调时钟到期，不等下一轮轮询才隐藏。旧11项/缺开关/v1记录明确拒绝，不增加兼容读取。

## 视觉验收

三视口核心与展开共6图均实际查看。所有新图固定标注“离线复现隔离库响应，非当前Worker状态”；报告事实来自实际公开响应，布局和故障场景是离线工程复现。未截取一台持续在线的服务。

| 视口 | 核心 | 同页展开 |
| --- | --- | --- |
| 1440 | [核心](assets/profile-refresh-20261019-1440-core.png) | [展开](assets/profile-refresh-20261019-1440-details.png) |
| 1024 | [核心](assets/profile-refresh-20261019-1024-core.png) | [展开](assets/profile-refresh-20261019-1024-details.png) |
| 390 | [核心](assets/profile-refresh-20261019-390-core.png) | [展开](assets/profile-refresh-20261019-390-details.png) |

核查只增一条紧凑提示，完整尝试/成功/计划与依据仍在原资料区展开，未新增二级页面。桌面短卡被长资料卡拉伸的问题由实际浏览器复现（增加1,013.3125px）后修复；1440/1024回归确认收展前后短卡高度差小于1px，手机长地址/指纹正常换行。6张精选图已与原截图逐字节校验。

## 未完成

日常API/Worker未启动，原库和日常库未升级；本机只读运行核对仍仅PostgreSQL监听15432。必须在用户确认数据保留方式、使用当前就绪数据库后，另验真实核查、心跳、重启与持续运行。下一报告模板、个股身份/公司资料/PE与完整已实施分红/TTM仍待完成；T24和整个产品计划不因本模块通过而勾选。
