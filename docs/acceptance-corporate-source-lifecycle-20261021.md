# 公司行动来源生命周期有限验收

## 结论与交付

0037公司行动来源有限单元通过：正常迁移事务捕获实际检查、独立私有合同、写前公开投影、逐来源原子投递、固定前缀与原收据证明，以及同页四阶段展示已接通。登记、应收、支付、拆股分别显示；处理中可以证明进度而仍保留故障，只有更晚的就绪检查核验通过才恢复。

采用事务捕获而不是修改冻结金融写者，取舍见[方案](corporate-source-lifecycle-plan-20261021.md)，精确边界见[合同](corporate-source-lifecycle.md)。只勾本模块；比较、决策窗口、持续运行与完整T19仍待验。不以游标ready、官方披露或TEST支付阶段宣称真实现金到账。

## 实际隔离PostgreSQL

最终 `artifacts/corporate-source-delivery-pg-final-20261021.xml`：7项通过，75.43秒，两个既有弃用警告。使用新进程加载最终存储校验，每项新建随机自有TEST库，正常迁移0037，实际核对58表／81个启用非内部触发器／13序列。五个来源与监测开关显式false、静态目录None；无Worker、API监听、远端来源或保留库升级。

| 场景 | 实际证据 |
| --- | --- |
| 策略与隐藏基准 | 正常业务故障→登记／应收进度→支付未确认等待→新收据支付／拆股就绪；隐藏实际账户、pair及submit身份不公开 |
| 同原收据复查 | 后续ready沿用原收据及阶段／前缀承诺，不声称新建阶段或新资金 |
| H0与时区 | 正常现金账户零修订、零阶段、最近阶段null；故障后同收据更晚检查；数据库Asia/Shanghai读取仍与UTC证明一致 |
| 原子性 | 平台事件及v4回执任一边界失败均回滚；实际提交后模拟响应丢失，重试不重复 |
| 并发／迟提交 | 两消费者互斥；小号晚于大号提交，包括当前批次内提交，仍获自己的回执，不用MAX水位 |
| 不可变保护 | marker更新／删除／截断及v4回执改删由原正常触发器拒绝，指纹保持 |
| 实际ASGI | 正常列表／时间线／ACK返回原DTO；GET保持业务指纹，ACK只追加精确平台版本，不改状态或投影 |

消费SQL守卫禁止查询当前action_jobs、valuation_jobs及其他可变任务，禁止反向账户锁与金融更新。固定H重放不可变事实、命令及原回执；每个action严格核确定性命令、请求和JSON类型精确的完整响应，并用自己的原收据验来源及阶段选择。当前coverage另核封存输入／注册表／已知条款／最终审批，不调用现在的provider或registry。

业务使用明确历史TEST时钟，来源捕获、投递及HTTP使用实际UTC。事实SQL登记、业务处理和事务提交语义不同，不能跨轴强排先后。若原写者选择后恰逢新歧义到期，不能还原中间选择时刻则保守未核验，不据此判定原交易丢失。

## 前后端与页面

- 后端最终非integration：12,789通过／1,349未选中，167.19秒，`artifacts/corporate-source-backend-final-20261021.xml`；两个既有弃用警告。专项已包含，不相加。
- 跨故障历史专项136通过，`artifacts/corporate-transition-history-offline-20261021.xml`：写者及重新计算哈希后的列表／时间线读取，跨fault、source_unverified、ACK保留最近已核验前缀。同H不换完整前缀，计数不倒退，新增阶段须超过旧H。离线临时替换检查函数的两项红控证实确实命中新校验，不是生产失败，stdout单独保留。
- 前端最终4,210通过／10显式跳过，`artifacts/corporate-transitions-frontend-final2-20261021.xml`。已加载历史完整前缀逐行、连续边及阶段锚点核验；第三页45事件的合法展示及篡改撤回另有回归，不能丢弃更早页锚点。
- 最终实际DTO跨栈1通过，`artifacts/corporate-source-crossstack-final2-20261021.xml`。默认不启用则跳过、不读取ignored工件，不计作通过。
- 最终离线浏览器11通过，1440／1024／390及305工程伴随四宽度，12图保存在 `artifacts/corporate-transitions-offline-final2-20261021/`。封闭路由仅提供编译资产和合成响应，拒绝未知请求、阻止Service Worker，无监听服务、API或数据库连接。
- 核心检查、原故障、四阶段、最近阶段及来源／平台两时间轴常显；OLD／NEW、原覆盖和指纹原页展开。主代理独立检查最终桌面摘要、390公开详情及305摘要，无横向溢出或标识截断。305是工程条件，不冒称真实320现场。
- 构建、全前端Lint、相关Prettier、全后端Ruff／653文件格式及diff检查通过。

最终实际capture为 `artifacts/corporate-source-public-api-limit20-20261020T200316Z-c010f819df9b467b93bf853923432393.json`，169891字节，SHA256 `31c963a4815faf34c34d40dd58986f61f23d70b3cad341186d15c2eb8100ba09`。全部实际请求limit20，16组列表、3组时间线及1次ACK原样交给生产解析器，无拼接或放宽。实际列表1—2条、时间线7／7／8条，未证明真实20条边界；离线长链不能替代。ASGI也不等于冷网络API或浏览器连接该库。

## 修正及历史范围

首PG主链误期望provider专属代码；原业务入口实际规范为RESUME_PROVIDER_UNAVAILABLE。仅修新测试期望，原失败XML及库身份保留，重新建库验证，不改业务错误语义。

独立复核补上布尔／数字严格区分、数据库时区归一化，以及跨故障／未知／ACK的最近已核验阶段锚点；不能只比较相邻成功。新前端校验因此正确拒绝旧合成夹具H9中阶段2→4的矛盾；夹具末端改为H11并独立承诺，未改真实capture或放宽解析。该次红输出只在对话中，未伪称有红XML。早期浏览器一项文案定位错误也只修测试定位，原目录与最终目录分别保留。

旧corporate可变采样PG场景已移除，由当前v4正常写者套件替代；旧comparison场景、隔离门禁和历史验收不删、不改标。

## 资源与日常服务

主代理独立按所有阶段XML检查16个精确库名／OID，UTC20:05:14全部不存在、相关连接0，含失败、候选及最终实验。审计保存在 `artifacts/corporate-source-independent-resources-20261021.json`。仅正常清理各测试自己新建的库，没有强制断连；验收工件保留。浏览器runner35800另于UTC20:09:37确认不存在。

日常 `laicai_local_20261020`／OID648138保持0033／53表；190日线、股票快照／收据摘要及计划、原Worker连接、六进程启动时间和8000／5173／15432监听均与先前核验一致。没有金融账户或事实。冻结金融／估值／比较环境摘要重算一致；未改日常服务、冻结金融源码、依赖或真实模拟许可。

## 复验与下一步

根目录离线命令：

```powershell
.\backend\.venv\Scripts\python.exe -m pytest backend/tests -m "not integration" -q
.\backend\.venv\Scripts\python.exe -m pytest backend/tests/test_corporate_source_delivery_pg.py -q
```

PG另须 `LAICAI_TASK_SOURCE_CAPTURE_ACCEPTANCE=1`、`LAICAI_E2E_DATABASE_ISOLATED=1`，以及私有 `LAICAI_TASK_SOURCE_TEST_ADMIN_URL`，限定loopback15432／laicai／逻辑占位库laicai_test_task_capture_admin；只连接postgres及自己新建的随机库，不把凭据写日志。默认跳过不是实际验收。

frontend目录运行：

```powershell
npx vitest run src/platform/corporate-transition-crossstack.test.ts
npx playwright test --config playwright.corporate-transitions-offline.config.ts
```

跨栈另须 `LAICAI_CORPORATE_TRANSITION_CROSSSTACK=1` 与绝对 `LAICAI_CORPORATE_TRANSITION_CAPTURE` 路径。

下一有限单元是比较来源，再接决策窗口。当前头持续Worker仍待独立验收：尤其T18G原九表运维白名单尚未闭合新来源journal／delivery及序列增量，更新头和表数不等于已适配或实测，不能为通过而放宽oracle。冷网络、真实20边界、跨日稳定、日常装载和完整T19也保持待验。
