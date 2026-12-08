# 比较来源生命周期有限验收

## 结论与交付

0038比较来源有限单元通过：正常事务捕获、独立私有合同、写前公开投影、逐来源v5原子投递、双侧固定前缀及完整／不完整报告忠实复现、同页质量与历史展示已接通。只勾本模块，不计完整T19、当前头持续Worker或产品整体完成。

选择SQL捕获而非修改冻结金融写者，取舍见[方案](comparison-source-lifecycle-plan-20261021.md)，语义见[合同](comparison-source-lifecycle.md)。pair为64位摘要，扩展共享列但旧家族仍严格UUID；不回填旧史，不把当前job或最新报告用于补造过去。

## 正常写者隔离PostgreSQL

最终 `artifacts/comparison-source-delivery-pg-final2-20261021.xml`：8项通过，72.17秒，两个既有弃用警告。每项新建随机自有TEST库，正常迁移0038并实核59表／84个启用非内部触发器／13序列。五个来源及监测开关显式false，静态目录None；未启动Worker、监听API或远端来源，未升级保留库。

| 场景 | 实际证据 |
| --- | --- |
| 完整／不完整及旧ID | 双侧H0／H2；原故障→完整A→估值阻断但W不变→不完整B→恢复估值并复用原A。历史最新仍B，不能取MAX；同A复查保持原时点和质量 |
| H0／W0及缺价 | 空估值和缺价均忠实核验不完整，保留原故障并等待；金额缺失仍null，不借旧complete回填。数据库Asia/Shanghai读证明与UTC相同 |
| 原子性 | 分别在比较平台事件追加后、精确v5 observed回执已flush后注入失败，断言确实命中并共同回滚；真实提交后模拟响应丢失，重试不重复 |
| 并发／晚提交 | 两消费者互斥；低ID晚于高ID提交，包括批次处理中提交，仍逐条获自己的回执，不用MAX水位 |
| 不可变保护 | marker改删／截断、比较journal与v5回执改删被正常触发器拒绝，完整指纹保持 |
| 实际ASGI及隐私 | GET业务指纹保持；ACK只追加精确平台版本，状态和投影不变。pair、隐藏基准、submit身份、数据库名及诊断不进入公开DTO |

消费SQL守卫禁止查询可变比较／估值／行动／确认任务、反向账户锁及金融更新。证明读取双方捕获H的完整不可变事实、命令和回执；原比较按自己的known及H／W／blocks复现，每个唯一引用估值再按自身R／known及原封存来源门槛复现。允许正常软拒、accepted≠supplied和缺点；不信任原reasons直接喂计算，不联网、不取今天的registry或带锁audit。

不完整核验只表示缺点被忠实重现，仍waiting且保留故障；不是恢复或质量变完整。只有严格更晚的完整verified检查才能恢复。质量包含明确起点，双侧四类计数与可比交集闭合；不以数据缺失代零收益。引用changed可以回到更旧报告，不表示新建。

## 前后端与界面

- 最终非integration后端13,420通过／1,356未选中，182.19秒，`artifacts/comparison-source-backend-final-20261021.xml`；两个既有弃用警告。以下专项均为重叠范围，不累加。
- 独立公开合同126、跨故障历史142项；历史组合341通过，`artifacts/comparison-source-history-offline-20261021.xml`。写者及重算哈希后的列表／时间线跨fault、未知及ACK保留最后核验前缀与所有已核验报告ID锚，允许A→B→A但拒绝同ID元数据／质量漂移。
- 新证明135项及原估值／确认／行动兼容组合505通过，`artifacts/comparison-source-results-compatible-20261021.xml`。覆盖多日多报告、原R后经济事实、软拒、原bar、严格JSON类型、完整输入及数学；不把纯测当真实行情或持续Worker。
- 最终前端4,334通过／11项显式跳过，`artifacts/comparison-transitions-frontend-final2-20261021.xml`。新跨栈默认跳过；显式最终实际DTO跨栈1项通过，另存 `artifacts/comparison-transitions-crossstack-actual-final2-20261021.xml`。
- 最终离线浏览器11通过，四宽1440／1024／390／305，12图存 `artifacts/comparison-transitions-offline-final2-20261021/`。封闭路由只提供编译资产及合成响应，拒绝未知请求并阻止Service Worker；没有监听API或数据库连接。
- 双侧H／W、核验、原故障、完整／缺失／不完整／无效点摘要常显；原范围、报告／检查／平台时点、OLD／NEW及指纹向下原页展开。主代理独立查看最终桌面摘要、390公开详情及305摘要，无横向溢出或标识截断。305是工程条件，不冒称真实320现场。
- 全前端Lint、相关Prettier与生产构建通过；全后端Ruff、669文件格式及diff检查通过。

最终原capture：`artifacts/comparison-source-public-api-limit20-20261020T204225Z-9adb8f5efa654184a523ed2c45a53484.json`，89,165字节，SHA256 `e5fe9641b1b1638949cdfa031d1b1a9efb932cb8ea117bfaee072f6b5080c940`。精确五键，6组列表、2组时间线、1次ACK原body交生产解析器，无拼接或放宽。全部真实GET请求limit20，但列表仅1—2条、时间线5／6条，各一页；没有证明真实20条边界跨页。ASGI不等于冷网络API或浏览器直连该库。

## 修正及保留范围

全量checkpoint的4处失败为旧关系矩阵／迁移数量断言：当前关系9种、迁移30个，保留旧四类及其他家族UUID约束，显式新增comparison/hash分支，未放宽历史DDL。原checkpoint XML保留，最终全量通过。早期采样预期及SQL参数断言亦已按退出可变采样更新，旧失败记录不改标。

首candidate的回执故障可能在更早ignored项抛出，只证明整批回滚。独立复核后限定到v5 observed回执已flush，assert命中，再以新进程重验；随后的闭包绑定Lint修正也在final2重验。四阶段1／8／8／8结果不相加。旧可变比较采样PG文件已删除，由当前正常写者套件替代；历史验收文档不删改，其他业务历史不动。

## 资源与日常服务

主代理独立读取四阶段XML的全部25个精确库名／OID，UTC20:44:09全部不存在，相关连接0，审计存 `artifacts/comparison-source-independent-resources-20261021.json`。仅正常清理各测试自己新建的库，没有强制断连；验收工件保留。浏览器runner39916亦确认不存在，跨栈runner各自正常结束。

UTC20:41:09起独立只读核对日常 `laicai_local_20261020`／OID648138：仍0033／53表，190条日线，股票快照／收据摘要及原核查计划、队列和Worker连接保持；六进程精确启动时间及8000／5173／15432监听保持。冻结金融／估值／比较环境摘要重算一致。未改日常进程、依赖、金融源码或真实模拟许可。

## 复验与下一单元

根目录：

```powershell
.\backend\.venv\Scripts\python.exe -m pytest backend/tests -m "not integration" -q
.\backend\.venv\Scripts\python.exe -m pytest backend/tests/test_comparison_source_delivery_pg.py -q
```

PG还需 `LAICAI_TASK_SOURCE_CAPTURE_ACCEPTANCE=1`、`LAICAI_E2E_DATABASE_ISOLATED=1` 与私有 `LAICAI_TASK_SOURCE_TEST_ADMIN_URL`，限定loopback15432／laicai／逻辑占位库laicai_test_task_capture_admin；只连接postgres及自己创建的随机库，凭据不写日志。默认跳过不计通过。

frontend目录：

```powershell
npx vitest run src/platform/comparison-transition-crossstack.test.ts
npx playwright test --config playwright.comparison-transitions-offline.config.ts
```

跨栈另需 `LAICAI_COMPARISON_TRANSITION_CROSSSTACK=1` 与绝对 `LAICAI_COMPARISON_TRANSITION_CAPTURE` 路径。

下一有限单元为决策窗口完整来源。当前0038持续Worker、T18G新journal／delivery与序列增量oracle、冷网络、实际20条边界、多日稳定及日常新版本装载仍待验；只更新工具头和59表计数不等于适配或实际运行。完整T19及产品整体保持未完成。
