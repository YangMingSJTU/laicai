# 公司行动与估值当前诊断验收

日期：2026-10-16。T19 站内提醒的后续工程单元；不等价完整告警历史、真实金融许可或持续后台上线。

## 范围和设计

比较新增不可变事件台账和读取现有检查游标两种方案：前者能保留完整异常历史，但需要迁移及后台发布；本单元选择独立只读投影，把现有当前诊断先接入页面，不用可变状态冒充不可变事件。后续历史台账和真实异常恢复仍在 TODO，不缩减完整 PRD 要求。

新增 `corporate_action`、`account_valuation`，与原四类共用同一 RR/只读快照、四项计数和固定分页。两次无锁批量 SELECT 只取当前游标、账户身份/修订和不可变基准 Pair；不调用会锁账户的详情/历史服务，不读账户 payload/projection、旧报告指针、原始证据、金融事实或金额，不改冻结源码、迁移、队列及 provider。

| 持久状态 | 提醒含义 |
| --- | --- |
| 普通 waiting/ready | 不制造提醒或恢复；ready 仅是该次检查的当前结果。 |
| blocked/incomplete，原因精确匹配已知缺项 | 信息级“待证据”；公司行动 13 个、估值 10 个受控原因，不把缺价当零收益。 |
| 完整性、时序、不支持事件、来源传输/存储故障或未知原因 | 当前“待处理”阻断；21 个已知错误显示受控中文说明，未知原因通用提示，不回显内部原文。 |

`action_jobs`、`valuation_jobs` 都覆盖每账户一条游标，没有失败尝试历史。`occurred_at` 仅表示最近检查发现，`attempt/recovery` 固定为空，不产生 closed/recovered；旧 report/input 引用及后来 ready 不能证明恢复。dispatch=True、scan.failed=0 也可能有业务 blocked，不作健康依据。

`account_job` 主体包含可见策略账户、实际 strategy/benchmark 角色、币种、当前/已检查修订及 next 计划。基准通过 Pair 同 scope/品种/币种校验，公开 object_id 也是可见 owner，不泄漏隐藏账户 UUID。归档、暂停、停止不排除检查；候选关系缺失/重复静态拒绝。

允许已检查修订落后于当前账户，页面突出“结果不代表当前版本已核验”，并明确基准修订属于基准侧。计划必须晚于最近检查，但可以早于 API 当前时间，不能据此宣称 Worker 在线或已经执行。全部主体字段和时点进入游标摘要，变化要求刷新，不混页。

## 页面和权限撤回

最近检查、具体原因、币种/角色、版本差异和重查计划常显；完整标识与记录口径同页展开。只提供可见账户同源 GET 导航，不提供重算/重试/资金修复按钮。

独立审查实证发现非 JSON 403/404 被转换成 502，旧账户诊断因此可能保留。保留[浏览器红测](../artifacts/account-job-alerts-browser-refusal-red-20261016.xml)两项失败；修复后失败响应保留原 HTTP 状态、只显示静态错误，撤回旧账户/修订/计数和链接。成功响应坏 JSON 仍拒绝为 502，不吞错误。新增 API/组件 12 项真实 Response 回归，含刷新与追加路径。

## 已完成验证

| 验证 | 当前结果 |
| --- | --- |
| 提醒、确认、当前诊断、扫描及健康后端/API | [692 通过](../artifacts/account-job-alerts-backend-final-20261016.xml)，2.90 秒；不是全部后端测试。 |
| 原保留库真实进程内 HTTP/PG | [1 通过](../artifacts/account-job-alerts-readonly-pg-20261016.xml)，1.78 秒。8 次新批量查询逐列检查、实际 scope 参数、RR/只读/无锁；45 表原完整指纹、原 manifest/baseline 与四份财务导出不变。 |
| 最终前端全量 | [1,686 通过](../artifacts/account-job-alerts-frontend-final-20261016.xml)，17.23 秒。 |
| 当前诊断专用浏览器 | [7 通过](../artifacts/account-job-alerts-browser-20261016.xml)，10.0 秒，含 HTML403/空404撤旧。 |
| 最终合并浏览器回归 | [32 通过](../artifacts/account-job-alerts-browser-accepted-20261016.xml)，42.2 秒；上述7项加原提醒/扫描12项、确认7项、图表故障6项，不能重复相加成39项。 |

保留库未播种新故障；实际当前诊断若为空不人为补造。非空等待、阻断、旧修订和基准映射由明确合成的纯测试/HTTP/严格 GET 浏览器验证，不宣称实际 Worker 已产生这些异常。

最初合同回归有 284 通过/2 失败，原因是旧测试仍断言四类覆盖；同步为明确六类后 286 通过，不删除测试或降级覆盖。失败报告 `account-job-alerts-contract-20261016.xml` 保留，不作最终通过证据。

六张专用截图均实际查看；另有 12 张原提醒/扫描、6 张确认及 12 张图表故障/恢复回归图逐张检查，无横向溢出或控件遮挡。截图为视口切片，不宣称所有滚动区域同时可见。

| 视口 | 核心诊断 | 基准旧修订及同页依据 |
| --- | --- | --- |
| 1440 | [截图](assets/account-job-alerts-1440-summary.png) | [截图](assets/account-job-alerts-1440-details.png) |
| 1024 | [截图](assets/account-job-alerts-1024-summary.png) | [截图](assets/account-job-alerts-1024-details.png) |
| 390 | [截图](assets/account-job-alerts-390-summary.png) | [截图](assets/account-job-alerts-390-details.png) |

构建、全前端 ESLint/Prettier、相关 Python Ruff 通过。主包 675.75 kB（gzip 195.89），仍有超过 500 kB 警告，不算性能验收。`index-DbwZl3hc.js` SHA-256 `b38e3c7d859b474fe4fb5c0c0df621f778d474407242c3ba39eb56c13bdd082d`；`index-BARy74Pk.css` 为 `837b82fad68db1e441237dc845c65949bfd457549accca8270b5383754ba2435`。

## 运行及后续

本轮仅只读验收和构建，未启停服务、迁移或启动 Worker。8000/8037 ready 均200，仍是原 PID49356/50012；5173为PID31484，Worker实际0。8000尚未装载新接口/合同，scans仍404；日历过期、扫描停在10-12，页面不得冒充当前健康。不以临时端口、代理或其他工具绕过前序启动拒绝。

收益对比需要双方修订与估值水位，后续单独建投影，不强塞本单元单账户主体。预测到期、决策窗口、安全事件、金融/预测心跳、完整历史恢复、5分钟可见性和持续实际运行仍待验；研究专用 Worker 恢复也不证明金融任务推进。真实模拟和新来源权限仍关闭，部署后置。见[总计划](../TODO.md)及[日常运行记录](local-daily-service-upgrade-20261011.md)。

同日后续已完成[比较/预测有限单元](acceptance-extended-alerts-20261016.md)，当前覆盖更新为八类；以上六类计数和测试结果是本单元当时证据，不与后续结果混称。完整历史、持续运行及真实许可仍待验。
