# 订单确认提醒工程验收

日期：2026-10-16。完成 T19 站内提醒的一个有限单元，不代表完整金融异常覆盖、持续 Worker 或真实模拟已开放。

## 实现与语义

比较前端逐账户读取和后端独立只读投影两种方案，采用后者：在原提醒的同一个 `REPEATABLE READ READ ONLY` 快照中批量读取确认任务与尝试，与研究/回测共用排序、计数和固定分页。不改冻结金融源码、不新增迁移、队列或后台任务，不重放或修复账户。

| 已存事实 | 页面含义 |
| --- | --- |
| 没有失败历史的 `waiting_evidence` | 信息级“待证据”，不计执行失败；展示原确认机会和下次检查计划。 |
| 已存 failed/expired 尝试或 failed 任务 | “待处理”；排队、执行、等待或未来重试计划都不证明恢复。 |
| 同任务后续成功且完整、有序尝试链可核对 | “已恢复”仅指确认任务；不证明全部成交、零成交、资金释放或新增财务事实。 |
| 正常初始等待、无故障排队/执行/成功 | 不制造异常或恢复记录。 |

`counts` 明确区分 `active/recovered/closed/waiting`；默认待处理列表及顶部数字包括 active + waiting。订单取消不是确认任务状态，不能推导提醒关闭。故障之后正常等待证据仍保留原故障，不抹去历史。

新 `order_confirmation` 主体仅含可见策略账户 UUID、实际确认角色、订单哈希、原 due 和 next 计划。隐藏基准经不可变 Pair 校验双方 scope、品种和币种后，链接可见策略账户；缺 Pair/owner/submit fact 的候选失败关闭，不静默当作零异常。暂停、停止、归档不排除确认任务。

TEST 金融读取先复用实际数据库隔离 gate；不满足时整页静态 403，不降级返回部分研究列表。来源取账户列，不信任绑定 JSON。不读取或返回 token、租约、原始证据、金额投影和财务 payload。主体、计划及其他候选事实均绑定游标，变化返回 409；未来计划不冒充已经执行。

## 页面与验证

概要常显等待/故障、账户/订单短号、原确认机会及计划；完整标识、原因和恢复依据同页展开。只有“查看账户”使用同源 GET，基准不直链隐藏账户。演示模式仅显式规范的 TEST 账户链接挂载既有工作区，不切全局模式或范围。

| 验证 | 实际结果 |
| --- | --- |
| 提醒/扫描/健康后端及 API | [435 通过](../artifacts/confirmation-alerts-backend-final-20261016.xml)，2.25 秒；不是全部后端测试。 |
| 保留 TEST 库实际进程内 HTTP/PG | [1 通过](../artifacts/confirmation-alerts-readonly-pg-20261016.xml)，1.79 秒。8 次新批量 SELECT 均 RR/只读/无行锁；45 表原指纹、原 manifest/baseline 和四份固定金融导出不变。 |
| 前端全量 | [1,624 通过](../artifacts/confirmation-alerts-frontend-20261016.xml)，19.40 秒。 |
| 专用严格 GET 夹具浏览器 | [7 通过](../artifacts/confirmation-alerts-browser-20261016.xml)，12.1 秒；含三视口、403 撤回旧数据及 scope 错配拒绝。 |
| 原提醒/扫描浏览器回归 | [12 通过](../artifacts/confirmation-alerts-regression-20261016.xml)，15.7 秒。 |
| 图表故障浏览器回归 | [6 通过](../artifacts/confirmation-alerts-charts-20261016.xml)，10.4 秒。 |

保留链通过有限服务调用形成金融确认事实，不等价于任务发布成功。实际 PG 本轮没有制造失败/等待/恢复，非空三态由明确合成纯测试、HTTP 和浏览器响应覆盖；不把夹具说成真实 Worker 异常恢复。

独立审查发现 `[failed, succeeded, succeeded]` 不可能链误判恢复，定向[红测 2 失败](../artifacts/confirmation-alerts-terminal-success-red-20261016.xml)复现后修复为静态拒绝；[绿测 192 通过](../artifacts/confirmation-alerts-http-pure-green-20261016.xml)及最终 435 项通过。未放宽断言或修改冻结金融环境。

六张专用截图全部实际查看，桌面/平板布局和手机长标识换行正常；12 张原提醒/扫描回归图和 12 张图表故障/恢复图也逐张检查。手机截图是视口切片，未展示整个长详情，不宣称全页同时可见。图表初次复验更新了原共享截图文件，随后改用 `confirmation-charts-*` 独立前缀重跑并检查，后续不会再覆盖旧图。

| 视口 | 核心信息 | 基准恢复依据展开 |
| --- | --- | --- |
| 1440 | [截图](assets/confirmation-alerts-1440-summary.png) | [截图](assets/confirmation-alerts-1440-details.png) |
| 1024 | [截图](assets/confirmation-alerts-1024-summary.png) | [截图](assets/confirmation-alerts-1024-details.png) |
| 390 | [截图](assets/confirmation-alerts-390-summary.png) | [截图](assets/confirmation-alerts-390-details.png) |

构建、全前端 ESLint/Prettier、相关 Python Ruff 和 diff 检查通过。主包 672.56 kB（gzip 195.16），仍有超过 500 kB 的构建警告，不算性能验收。主包 `index-C_Q2czun.js` SHA-256 为 `9dfd8bafe4f06bc24c6d87170779a58dcacdbe5f8daaba043343fd14c819dad9`，CSS `index-CWxqgua2.css` 为 `9d4f4bd8eac1b9a8d3935f9eea88411b3349407397525a7597b6254799c91380`。

## 运行边界与下一步

本轮检查 8037 只读预览和日常 8000 的 `/api/v1/ready` 均为 200，5173 可访问；8037 已运行，不重复启动。明确 TEST 策略账户详情 GET 也返回 200，浏览器打开请求已提交。随后再次执行原只读 PG 专项 [1 项通过](../artifacts/confirmation-alerts-post-preview-readonly-pg-20261016.xml)，1.65 秒，原指纹和四导出仍不变；这是同一范围的复验，不是额外非空异常覆盖。未启停服务、迁移或运行 Worker。

日常仍为原 API PID 49356，未装载新的扫描/确认提醒合同；扫描 GET 仍 404。Worker 实际为 0，行情返回 `CALENDAR_COVERAGE_EXPIRED`、`worker_status=late`，最后扫描 `2026-10-12T07:20:26.295054Z`。旧 reason OK 不是当前健康证明。此前服务切换执行被拒绝，本轮未换工具或端口绕过。

待允许执行日常更新后，再验收接口装载、唯一持续研究 Worker、两项真实扫描推进及实际正式窗口；完整公司行动/估值/预测/安全异常、五分钟可见性、多日运行及全产品恢复仍待验。真实模拟与新来源权限不开放，部署仍后置。另见[日常记录](local-daily-service-upgrade-20261011.md)及 [TODO](../TODO.md)。

同日后续已增加[公司行动/估值当前诊断](acceptance-account-job-alerts-20261016.md)，总覆盖变为六类并复验原确认七项；该模块只说明当前检查，不补造恢复历史。本页435/1,624等是本阶段原报告，不与后续692/1,686测试数量混算。日常旧进程和持续运行待办不变。
