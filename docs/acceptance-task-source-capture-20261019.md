# 任务来源持久捕获：第一阶段验收

日期：2026-10-19。结果：持久捕获工程阶段通过，完整来源告警仍未完成。按[来源记录合同](task-source-journal.md)继续实施消费与同页展示，不把落库当作顶部告警投递成功。

## 实际交付

- 正常迁移 `0030_task_source_events` 接在0029后，新增安装标记、来源事件两表和研究/回测Run/Attempt四个捕获触发器；注册观察复用研究表。没有回填既有行。
- 闭合 OLD/NEW 只保存当前行的受控投影。Attempt的父身份独立放在本次SQL的context，不复制父状态、完整request/environment、token或队列参数。
- 数据库落盘前校验规范UUID/品种/哈希与计数；非法身份静态拒绝，不先落库再等DTO发现。已知原因精确映射、未知文本归受控代码；样本不足、已有有效观察与取消保留各自语义。
- 禁止事件/安装标记的改删及TRUNCATE，拒直接伪造插入和来源主键移动；显式降级先停止新捕获，有任何事件即拒绝删史。没有新增平台锁或反向业务锁。
- 当前代码、readiness、迁移图与说明统一0030；0028/0029不能冒充当前就绪。冻结金融源码、依赖锁、真实来源审批及原库没有改动。

## 实际验证

| 检查 | 最终结果 | 证据 |
| --- | --- | --- |
| 后端非 integration | 7,278 passed；1,216 integration deselected，43.78s | [JUnit](../artifacts/task-source-capture-backend-final-v2-20261019.xml) |
| 新自有PG专项 | 4 passed，12.10s；各用一个正常迁移的新库，结束正常清理 | [JUnit](../artifacts/task-source-capture-pg-final-v2-20261019.xml) |
| DTO/迁移图/readiness专项 | 99 passed，包含于全量 | [JUnit](../artifacts/task-source-capture-contract-final-20261019.xml) |
| 静态检查 | 全backend Ruff、15个本轮Python文件格式及diff检查通过 | 本机当前代码 |

专用测试包含于全量，不重复加总。两个既有FastAPI/Starlette弃用警告保留；没有改包清警告。没有前端生产代码变更，本轮未重跑浏览器或新增UI截图。

四个PG用例通过正常研究、注册观察和回测函数验证：attempt0阻断/错过没有假Attempt；失败、重试及后续成功的实际观察/快照/报告引用保留；回测失败Attempt随后被取消时，原失败SQL边仍可读。业务、真实队列与journal共同回滚，多次flush各自保留，未flush赋值和token-only不造事件；UTC六微秒不受会话时区影响。

并发实际检查平台锁不阻塞业务写者、同Run锁仍串行，以及较小来源ID未提交、较大ID先提交后，小号仍能正常提交并读取。**这不是consumer或投递验收**，没有创建虚构回执或用MAX排除小号。直接伪造、改删、主键移动、文本式身份/已有坏引用及有史降级均静态拒绝；独立READ ONLY读取前后全库指纹一致。财务、平台异常及Worker健康回执表保持空，没有伪造金融或持续运行结果。

连接只涉及本机postgres管理库和helper新建、标记、核验所有权的随机TEST库；不连接、迁移或指纹读取原保留源/日常库。没有监听API、常驻Worker、真实供应商或容器运行。

## 验收中修正的测试假设

首轮[3通过/1失败](../artifacts/task-source-capture-pg-20261019.xml)：原表CHECK先拒绝未知kind/mode，AFTER触发器不可能看到它们。保留原约束，改为实际允许字段的DML检查，并单独验证防御性enum helper，没有为测试关闭约束。

第二轮[3通过/1失败](../artifacts/task-source-capture-pg-final-20261019.xml)：新增断言把回测的Attempt.failed套给注册观察；真实研究 `retry_or_finish` 写的是已结束的retry_wait。现严格核对该原状态、原因和finished_at，不修改业务写者或宽泛放行状态。最终四项全部通过。

初版PG安全包装仍会显示原DBAPI异常链，虽只有合成哨兵、没有真实凭据，也不能称静态化。已用显式`raise ... from None`修复；5项无数据库回归检查两类驱动异常、context/decorator和实际traceback渲染，确保私密哨兵不显示。该测试包装不代替独立CLI或全项目安全审计。

## 监测器停止可靠性

同轮修复 `incident_monitor.run_monitor`：终止Future/真实producer抛CancelledError时不再反复shield空转；仍保留外部取消后等待真实线程收尾。8项新增回归先复现红测，再验证两个终止形态、成功/失败与取消竞态、真实Event阻塞线程的重复取消，未提前报stopped或虚构提交。相关组合133项、最终全量均通过，不启动实际监测服务。

## 未完成项

下一步实现逐事件投递回执、有限READ COMMITTED消费、原任务主体的新版本化证据、采样所有权与absence隔离，再接既有同页时间线。消费与平台追加须同事务，未知提交与双消费者单独验收；明确成功须核验原不可变结果引用，取消不等于恢复。

本阶段只保留安装后实际执行的受控INSERT/UPDATE投影，不是全行审计、Python赋值历史或独立提交时点；归一化相同的未知原因也可能不增加事件。注册前元数据阻断、其他金融/安全来源、持续运行与五分钟可见性仍缺；旧史仍不完整。T19总项、真实正式预测/模拟许可及日常服务恢复均不勾选。
