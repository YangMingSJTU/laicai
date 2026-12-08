# 决策窗口登记与错过提醒验收

日期：2026-10-16。T19 后续工程单元，当前提醒覆盖九类；不宣称完整异常台账、真实模拟或持续后台上线。

## 设计与实现

比较逐账户详情、独立只读聚合和完整新告警台账三种方案。详情会引入金融重放锁及逐账户请求；新台账适合后续不可变异常与确认关闭，但有迁移和发布责任。本单元采用独立聚合，先接通已有登记事实；不把其可变检查列冒充完整历史，台账需求继续保留。

一批无锁 scalar SELECT 在原 `REPEATABLE READ READ ONLY` 快照中读取窗口、账户/发布身份及原 resume 事实的最小列。没有金融 payload/projection/binding、日历内容、金额或行情读取，没有入队、补单、重算或冻结源码修改。TEST 隔离 gate 核实际数据库；缺账户/发布/epoch、基准角色、哈希或时序错误整页静态拒绝，不漏掉候选后假装正常。

| 情况 | 公开含义 |
| --- | --- |
| 普通 waiting，尚未截止 | 不制造提醒；next 刚到不等于异常或后台在线。 |
| 精确六组状态＋原因 | info 等待：等有效正式观察、原单确认或四种明确证据缺项。 |
| 完整性、传输/存储、折叠就绪错误或未知原因 | 当前 active 阻断；受控中文说明，不回显原始文本。 |
| active 登记已过原截止、尚未更新终态 | 派生 overdue/warning，仍保留原 source 状态；不能冒充已持久化 missed 或证明没有交易。 |
| 已登记 missed | 历史错过仍需核对，不能补做；新窗口、暂停/归档或新 epoch 不伪造恢复。 |
| submitted/no_trade 附后续覆盖缺口 | 原登记结果保持，提示该次推进未能登记后续窗口；不表示后来没有新窗口。 |

不能仅看原因码：`REGISTERED_FORMAL_OBSERVATION_REQUIRED` 在 waiting_input 是尚无有效正式输入，在 blocked 也可能表示已有输入无效。`RESUME_READINESS_BLOCKED`、未结事项和公司行动未核算都折叠了多种问题，不一概软化成等待。

读取全部候选窗口，不使用仅选最新的账户 summary，因为 missed 后正常 advance 就可能立刻覆盖旧窗口。历史错过暂仍计 active，页面明确数字不是未读数或可重试任务数；确认关闭、独立历史计数及不可变异常发布仍待后续台账，不能把这个限制写成完整 PRD 已完成。

窗口保持原收盘、独占截止和执行机会。注册观察有效期可早于窗口截止合法产生 missed；两个窗口过期原因则要求已到截止。后继覆盖列没有独立发现时间，所列 last check 只作原处理参考，不补造故障时点。

## 页面与契约

常显可见账户短号、登记状态、决策收盘、原窗口起止、最近检查、原下次计划和后续缺口。完整窗口/恢复登记/发布 ID 及原执行时段同页展开，只提供规范同源账户 GET 链接；保留三导航，无新页面、重试/恢复/补单按钮。

12 字段主体与五种受控原因严格匹配，其他主体及 attempt/recovery 为空。所有字段进入固定游标摘要，合法变化409；晚于首批截止的已观测时点拒绝。未来原机会和计划可以合法存在，只核UTC和原窗口边界，不误作未来事故。403/404撤旧、跨范围/坏响应拒绝沿用原边界。

## 实际验证

| 验证 | 结果 |
| --- | --- |
| 相关后端/API及调度纯回归 | [1,443通过](../artifacts/decision-window-alerts-backend-final-20261016.xml)，4.70秒；含新读取器111、组合契约71、HTTP49及原调度40项，不是全后端。 |
| 原保留库真实进程内HTTP/PG | [1通过](../artifacts/decision-window-alerts-retained-readonly-pg-20261016.xml)，1.75秒。48次任务/诊断查询确认RR/只读/无锁；原45表完整指纹、原文件和四份财务导出保持。 |
| 新临时库非空真实PG/HTTP | [1通过](../artifacts/decision-window-alerts-nonempty-pg-20261016.xml)，3.86秒。正常业务路径提交四账户、四条提醒及一份无需交易回执；真实独立只读连接读取，不是fakeSQL或未提交共享事务。 |
| 最终前端全量 | [1,921通过](../artifacts/decision-window-alerts-frontend-final-20261016.xml)，18.69秒。 |
| 新模块浏览器 | [8通过](../artifacts/decision-window-alerts-browser-20261016.xml)，13.26秒；三视口五场景、同页12字段、精确GET链接、HTML403/空404撤旧、错范围/未来观测拒绝及旧missed保留。 |
| 原五套浏览器回归 | [39通过](../artifacts/decision-window-browser-regression-20261016.xml)，56.9秒；原32项及比较/预测7项，与专用8项分开，共47项。 |

非空PG使用新随机、正常迁移的自有 TEST 库。四场景为实际 waiting_input、截止时正常 dispatch 的 missed、未调度 waiting 过截止派生提示、真实 no_trade 回执附 NEXT_COVERAGE_MISSING。missed 账户随后正常暂停并新 resume，旧 epoch 错过仍可见；实际窗口行多于四条，不能把提醒数当总窗口数。

提交后由另一连接读取，SQL拒绝写入/锁及生产函数调用；临时库读前后全部表/结构/序列指纹一致，配置的原保留来源库也不变。结束按名字/OID/owner/COMMENT核验，仅清理本次临时库和合成记录，不强制断连、不清理原库。无API/Worker子进程；只有有限正常迁移子进程。

组合HTTP初测327通过/1失败，是测试变更的开盘时间超过原收盘，正确503而非合法变更409；[诊断XML](../artifacts/decision-window-alerts-contract-provisional-20261016.xml)保留。调整测试为合法时序后HTTP49通过，未放宽产品约束。读取器初测的两项失败来自将 `strategy_releases` 误命中 `lease` 子串的测试断言，修正为列限定断言，不当作产品缺陷红测。

浏览器全部严格GET合成夹具，未匹配API/外网/非GET均拒绝，没有真实API或后台推进。新六图实际逐张检查，另复核八张旧模块移动端代表图；没有宣称全部45张回归图都人工重看。自动断言覆盖页面横向溢出、固定页头及控件可达；截图为真实视口切片，不是拼贴或全部滚动内容同时可见。

| 视口 | 核心 | 同页展开 |
| --- | --- | --- |
| 1440 | [截图](assets/decision-window-alerts-1440-summary.png) | [截图](assets/decision-window-alerts-1440-details.png) |
| 1024 | [截图](assets/decision-window-alerts-1024-summary.png) | [截图](assets/decision-window-alerts-1024-details.png) |
| 390 | [截图](assets/decision-window-alerts-390-summary.png) | [截图](assets/decision-window-alerts-390-details.png) |

构建、相关Ruff、前端lint/格式检查通过。主包697.28kB（gzip201.04），仍有500kB警告，不是性能验收。`index-80wISh2b.js` SHA-256为`52d767891ecc2407baaee544bd42b300f0983cd5fb09367a7e05310c52d7ab8e`；`index-SZ8SnqLs.css`为`4f59e0e3525aafa391a6d1e642a28983ac0011c01b579441b6e4b816d7b00d7f`。

## 运行与后续

8000/8037/5173仍为原PID49356/50012/31484，前两者ready200；Worker0，日常8000尚未装载新九类接口，scans404。未启停这些服务、改变代理或绕过前序执行拒绝；临时测试库迁移不等于日常升级。

持续金融/预测扫描、不可变异常台账与确认关闭、独立历史错过统计、安全事件、实际检测后5分钟可见性仍待验。research-only明确跳过决策扫描，即使恢复研究Worker也不能证明本模块持续处理。真实权限、来源、部署及T19总项保持待验，见[TODO](../TODO.md)和[日常运行记录](local-daily-service-upgrade-20261011.md)。

后续当前代码已完成[11入口统一扫描边界](acceptance-full-scans-20261016.md)，包括决策扫描的实际调用时点、阶段和模式策略；真实持续金融/消费者运行仍未验收，不把新模块的stub/只读证据回填成本单元的持续运行结果。
