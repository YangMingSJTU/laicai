# 确认来源生命周期验收 · 2026-10-21

## 结论与范围

确认 Run/Attempt（运行/尝试）的事务捕获、逐来源原子投递、不可变完成证明和同页时间线有限单元通过。当前头为 `0035_confirmation_source_events`；新空库实测 **56 表、75 个启用的非内部保护触发器、13 个序列**。未修改生产金融模块或依赖锁，旧0034实验保持原版本证据。

本单元仅覆盖隔离 TEST 合成账户，不是完整 T19、日常金融启用、真实交易许可或0035后台进程持续运行验收。实现边界见[技术合同](confirmation-source-lifecycle.md)。

## 真实数据库与接口

`backend/tests/test_confirmation_source_delivery_pg.py` 最终整组 **10 通过**，耗时48.04秒，每项创建并清理新的所有权核验空库；未采用日常或保留库。

- 正常缺证据为信息等待；真实失败后排队、运行仍保留故障。
- 正常业务函数分别完成新增确认、零成交取消、原订单已终态且本次无新事实。零成交的数量、费用、冻结额和现金另核，不由任务成功推导全部成交。
- 逐条消费时，只有成功 Run 与同代 Attempt 两边到齐，精确命令、原订单、响应修订与固定账本前缀均核实，才显示有依据的完成。
- 告警追加与回执共同回滚；实际提交完成但响应丢失后，重试不重复投递。双消费者、晚提交的小编号以及批次中提交均验证，不使用最大编号水位。
- 历史、回执及捕获标记禁止更新、删除和清空；直接插入来源被拒。失败插入合法消耗一个序列编号，未回退序列。
- 消费查询禁止读取六张可变任务表、取得业务行锁或修改金融/队列表。后续可见所有者事实不改变隐藏基准的固定证明；**同账户旧修订之后新增事实**仅另有纯重放回归，不冒充该PG场景。

真实 FastAPI 应用经 TestClient（进程内HTTP客户端）读取自有PG：全部 GET 使用原只读事务，前后完整指纹相同。公开列表、时间线及 ACK（确认已阅）不含隐藏基准UUID、配对和私有提交事实；ACK保留原公开快照、状态及故障。这不是冷启动API网络验收。

证据：[整组PG](../artifacts/confirmation-source-delivery-pg-final-20261021.xml)、[实际20条请求](../artifacts/confirmation-source-delivery-pg-asgi-limit20-20261021.xml)。

## 前后端与页面

实际公开响应经生产前端解析器显式跨栈 **1通过**。新封套包含8组真实列表、3组时间线（14／14／15事件）及1次ACK，SHA-256：`59132890753a207f062d4d0a77d0d6a21f82bd08e57be0ed3c215db1580be9a9`。

首次跨栈拒绝的是测试录制的每页1／2条响应，页面生产请求固定20条。未放宽解析器或改造JSON；同一业务阶段额外发出真实20条GET，保存[新封套](../artifacts/confirmation-source-public-api-limit20-20261020T185946Z-8c698362ac65447d9a99fdfc8ba9732b.json)后通过。原[失败JUnit](../artifacts/confirmation-source-crossstack-20261021.xml)及旧JSON均保留。实际20条边界跨页未证；PG小页跨页和离线21事件跨页是不同证据，不拼成端到端结论。

最终构建上的离线 Chromium（浏览器）**10通过**，覆盖1440、1024、390及305工程伴随宽度，共12图；所有请求均拦截履行，未知请求拒绝、Service Worker（后台脚本）阻断，无监听服务。检查同页摘要／公开依据／时间线、跨页、正常等待、无新成交、403／404及异常200撤回。主代理人工查看桌面摘要和移动时间线，完整ID换行、无横向溢出。

页面：[桌面摘要](../artifacts/confirmation-transitions-offline-final-20261021/confirmation-transitions-o-d4fdc-confirmation-same-page-1440/confirmation-1440-summary.png)、[手机时间线](../artifacts/confirmation-transitions-offline-final-20261021/confirmation-transitions-o-d9427--confirmation-same-page-390/confirmation-390-timeline.png)。图片是离线合成界面，不是日常库已出现上述记录。

## 最终回归与修复

| 检查 | 实际结果 |
| --- | --- |
| 全后端非集成 | 11,828通过，1,336未选中 |
| 全前端默认运行 | 3,953通过，8个显式门禁跳过 |
| 真实公开响应显式跨栈 | 1通过，跳过项不计为通过 |
| 后端边界专项 | 335通过，与全量重叠不相加 |
| 构建、Ruff、623文件格式、前端静态检查 | 通过；既有大包与弃用提示保留 |

本轮补住旧未知故障替换较晚原故障、迟到旧尝试借用新成功对、历史交接伪造采样故障及事实登记时间越过成功捕获的问题。登记时间不等于提交时间，也不能被强制要求晚于业务处理时间。

证据：[后端](../artifacts/confirmation-source-backend-final-20261021.xml)、[前端](../artifacts/confirmation-source-frontend-final-20261021.xml)、[显式跨栈](../artifacts/confirmation-source-crossstack-default-page-20261021.xml)、[边界专项](../artifacts/confirmation-source-boundary-final-20261021.xml)。

重跑入口（仓库根目录；浏览器命令在 `frontend/`）：

```powershell
.\backend\.venv\Scripts\python.exe -m pytest backend/tests -m "not integration" -q
npm --prefix frontend test
npm --prefix frontend run build
npx playwright test --config playwright.confirmation-transitions-offline.config.ts
```

真实PG仅运行该专用测试文件，须显式设置 `LAICAI_TASK_SOURCE_CAPTURE_ACCEPTANCE=1`、`LAICAI_E2E_DATABASE_ISOLATED=1`，以及私下配置 `LAICAI_TASK_SOURCE_TEST_ADMIN_URL`：逻辑库名固定 `laicai_test_task_capture_admin`，角色 `laicai`、主机 `127.0.0.1:15432`，实际只连接 `postgres` 与新随机自有库，不采用占位库或日常库。显式跨栈需 `LAICAI_CONFIRMATION_TRANSITION_CROSSSTACK=1` 与 `LAICAI_CONFIRMATION_TRANSITION_CAPTURE=<本机新封套绝对路径>`，在 `frontend/` 运行 `npx vitest run src/platform/confirmation-transition-crossstack.test.ts`；默认跳过不读工件。

## 独立清理与日常保护

主代理于UTC **19:01:23** 独立核对各轮JUnit记录的30个具体库名及OID：残留库／OID和会话均为0，仅删除本轮合成测试库，可从测试重建。没有启动测试Worker或API监听进程。

日常库仍为 `laicai_local_20261020`、OID648138、0033，190条日线、原股票快照／收据摘要、计划与零金融事实保持；六个进程启动身份及8000／5173／15432三个本机监听均未改变。[独立记录](../artifacts/confirmation-source-independent-resources-20261021.json)保留实际检查值。三份金融环境摘要仍分别为 `b1d23ed6…`、`13b6a640…`、`117753e9…`，未因观察层接线改变。

下一单元优先接估值游标的完整生命周期；公司行动、比较、决策窗口、安全事件、多日运行和恢复后页面验收继续待办，不勾T18或T19总项。
