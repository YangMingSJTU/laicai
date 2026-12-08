# 账户估值来源生命周期有限验收

## 结论与交付

0036估值来源有限单元通过：正常迁移事务捕获、独立私有合同、写前公开投影、逐事件原子投递、固定前缀／原报告证明和同页详情已接通。正常资料等待不是处理故障；原报告可以早于故障，后续检查可以沿用原报告；引用首次／变化／沿用均不冒充新建报告或金融变化。

实施比较两条完整路径，选择SQL事务捕获而不是修改冻结金融写者，取舍见[方案](valuation-source-lifecycle-plan-20261021.md)，详细边界见[合同](valuation-source-lifecycle.md)。只勾本模块，T19总体、公司行动／比较／决策窗口完整来源与持续运行仍待验。

## 实际隔离PostgreSQL

最终 `artifacts/valuation-source-delivery-pg-final-20261021.xml`：7项通过，31.09秒，两个既有弃用警告。每项创建新的随机自有TEST库，正常迁移到0036，实际核对57表／78个启用非内部触发器／13序列。五个现有开关显式为false，静态目录为None，不从父环境启动监测器或采集。没有Worker、API监听端口、真实来源或保留库升级。

| 场景 | 实际证据 |
| --- | --- |
| 策略与隐藏基准 | 正常业务写入故障→缺价等待→完整报告→后续故障→同ID旧报告复查恢复；不公开隐藏账户／pair／submit身份 |
| H大于R | 策略侧正常新submit冻结资金，使捕获头H3仍合法对应报告R2；复核原输入及原报告不变 |
| H0／R0 | 正常现金账户的零修订报告；后续故障与更晚同报告检查，无虚构事实 |
| 原子性／结果不明 | 事件或回执边界失败回滚；实际提交后模拟响应丢失，正常重试不重复投递 |
| 并发／晚小号 | 两消费者正常互斥；另一个账户的小号晚提交，含当前批次中提交，仍有独立收据，不用MAX水位 |
| 不可变保护 | marker更新／删除／截断及v3回执改删均由正常触发器拒绝，前后指纹保持 |
| 正常API | ASGI TestClient读取实际列表／时间线／ACK；RR只读GET指纹保持，ACK仅版本+1且状态／投影不变 |

消费者SQL另受检测：不能读取可变valuation_jobs及确认／研究／回测任务，不能锁或更新金融账户。平台投递前后完整业务指纹保持。证明只用捕获H的不可变事实、命令、回执和原报告封存输入；原报告按原R／known_at复算，不借当前审批或provider。

账户、报告和输入使用明确的历史TEST业务时钟；来源捕获、收据及HTTP使用真实UTC。SQL事实登记时间不等于业务处理、报告finished_at或事务提交时间，不能跨语义强排先后。这些是合成工程证据，不是历史市场表现。

## 前后端与页面

- 后端非integration全量：12,173通过／1,343未选中，119.61秒，两个既有弃用警告，`artifacts/valuation-source-backend-final3-20261021.xml`；不与专项相加。
- 前端全量：4,062通过／9显式跳过，`artifacts/valuation-transitions-frontend-final-20261021.xml`。
- 实际公开DTO跨栈：1通过，`artifacts/valuation-source-crossstack-final-20261021.xml`；默认不开开关则跳过，不读取ignored工件。
- 离线浏览器：11通过，1440／1024／390／305工程伴随四宽度，12图，目录 `artifacts/valuation-transitions-offline-20261021/`。纯封闭路由仅fulfill编译资产与合成响应，拒绝未知请求、阻止Service Worker，不启动监听服务或访问真实API。
- 摘要常显状态、原故障、报告依据与检查／平台收取时间；完整OLD／NEW、指纹及时间线在同页展开。验证文档宽度、按钮／文本／展开内容几何、权限或坏响应撤回及离线21条分页。主代理独立查看桌面摘要、390公开详情和305摘要三张代表图，无横向溢出或截断标识。
- 构建、Lint、636个Python文件格式及diff检查通过；原Vite大分块提示和两个后端弃用警告保留。

最终实际capture为 `artifacts/valuation-source-public-api-limit20-20261020T193435Z-15123708f776436aac5a3c44b02a77de.json`，114146字节，SHA256 `85db6f921802d03a75b80beb3f8892ebaece2cd598620acba4a7dbe7e3007d36`。所有请求使用生产limit20；12组列表、3组时间线、1次ACK原响应交给生产解析器，不拼接或放宽解析。实际列表仅1—2条，时间线5—6条，未证明真实20条边界跨页；离线21条不能替代该实证。这不是冷网络API或真实浏览器连接该库的验收。

## 失败记录与修正

首次PG主链的每次approve重新写审批时点，正常输入哈希变化导致新报告，未满足“同报告复用”的测试前提。修为一次封存原审批再恢复，重新创建库验收；未修改金融生产源码或原历史。原 `valuation-source-delivery-pg-http-step1-20261021.xml` 保留失败。

全量后台首检查在并行实现过程中捕获未同步合同／测试，后续最终整组重验；稳定表断言按57减9改为48，未扩宽运维差量许可。前端首次全量有一项既有导航时序失败，原 `valuation-transitions-frontend-full-20261021.xml` 保留；独立导航4项和最终全量通过，未修改导航代码。

## 资源与日常服务

主代理独立按所有阶段XML核对15个精确库名及OID：UTC19:35:39均不存在，相关连接为0，包含失败实验和最终7库。只清理各测试自己创建的库，未强制断连。完整目标与日常核验投影保存在 `artifacts/valuation-source-independent-resources-20261021.json`。

日常 `laicai_local_20261020`／OID648138保持0033：190条日线，股票快照／收据摘要与计划、原Worker连接、六进程启动时间及8000／5173／15432监听均不变；没有金融账户或事实。金融／估值／比较环境摘要在UTC19:37:04重算，与模块开始时一致；未改冻结金融源码、依赖、真实模拟许可或日常API／Worker。

## 复验命令与未完成项

从根目录运行非集成测试；PostgreSQL仅使用拥有的随机TEST库与原隔离门禁，管理员URL只通过私有环境传入，不写入日志或文档：

PG命令另须明确设置 `LAICAI_TASK_SOURCE_CAPTURE_ACCEPTANCE=1`、`LAICAI_E2E_DATABASE_ISOLATED=1`，以及私有 `LAICAI_TASK_SOURCE_TEST_ADMIN_URL`（loopback15432、用户laicai、逻辑占位库 `laicai_test_task_capture_admin`）。帮助程序只连接postgres和它自己新建的随机库；默认跳过不是实际验收。

```powershell
.\backend\.venv\Scripts\python.exe -m pytest backend/tests -m "not integration" -q
.\backend\.venv\Scripts\python.exe -m pytest backend/tests/test_valuation_source_delivery_pg.py -q
```

浏览器和跨栈命令在frontend目录执行。跨栈另要求 `LAICAI_VALUATION_TRANSITION_CROSSSTACK=1` 与绝对 `LAICAI_VALUATION_TRANSITION_CAPTURE` 路径：

```powershell
npx vitest run src/platform/valuation-transition-crossstack.test.ts
npx playwright test --config playwright.valuation-transitions-offline.config.ts
```

当前头持续Worker、冷网络API／实际数据库浏览器、真实20边界、跨日稳定及完整T19尚未验收。下一个最小单元为公司行动来源生命周期；完整行动覆盖、入账许可和现金完成不能从官方披露或游标ready推导。
