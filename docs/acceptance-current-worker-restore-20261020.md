# 当前0034非空金融链备份恢复验收

## 结果与范围

T18C 通过：一次新自有 TEST 实验，在当前生产 Worker 完成原订单确认、现金分红及一次重启后，停写备份，恢复到另一个新建空库。双方金融重放、全表与结构指纹、保护触发器、序列参数/状态和策略固定两导出一致；读取未改变库。两库和测试进程已清理，日常0033服务未切换。

采用[独立当前版本编排方案](current-worker-restore-plan-20261020.md)，复用 T18B 和通用只读指纹，不扩展绑定旧库/升级步骤的历史入口。新增代码仅为 `backend/tests/current_worker_restore_{acceptance,database,tools,checks}.py` 及对应离线测试；没有改生产金融模块、时钟、扫描周期或数据库迁移。

本次输入明确为合成 TEST，不证明真实支付、当前非空拆股/估值/比较、多日持续或恢复后 Worker；T18 总项保持待验。独立分红查询的两表本次为空，不能声称非空查询历史恢复已验。

## 实际运行

唯一产物目录：`artifacts/current-worker-restore-20261020T145008Z-e303a60dd15847f6812c54cee6a14a13/`。

UTC `14:50:08.106629` 至 `14:51:23.408843`，75.302 秒。`receipt.json` 为 `passed`；其中实际 Worker 观察仍共用原 90 秒上限。未以 mock 或设计文档替代实际结果。

| 项目 | 实际值 |
| --- | --- |
| 源库 | `laicai_test_process_a6bac11450d34fcc906bb2faba5074fd`，OID `764700` |
| 恢复库 | `laicai_test_restore_94f8a33fb45c4e72976c902108bc8b88`，OID `766021` |
| 首 Worker | PID `15624`，run `3d24734389344f958f7f38b737a4dfa4`，PG presence `17632` |
| 第二 Worker | PID `45288`，run `829b0d646c6049be9289478e47a580fe`，PG presence `11092` |
| 工具 | 固定本地 PostgreSQL `17.11`，dump PID `38648`、restore PID `3112`，均确认退出 |
| 归档 | `backup.dump`，345369 字节；SHA256 `e60bf0a05b83ff61e7df7a9be780a3f57fc8fe553b41697ddc40b6dada66760d` |

源库正常迁移到 `0034_stock_distribution_queries`；目标为新 `template0`、零 public 表，恢复前不执行迁移，不覆盖任何已有库。源/目标名称、OID、专属标记不同，恢复前后目标实际身份不变。原描述符、context hash、事实及收据时间均原样保留，没有按目标物理库名重写历史。

## 内容与只读核对

双方原订单由首 Worker 在 `14:50:14.242651` / `14:50:14.525124` 确认；正常下一扫描完成双方 record/accrue/pay，第二 Worker 获得独立运行、PG presence 和健康任务后没有重复记账。

| 项目 | 策略 | 基准 |
| --- | --- | --- |
| 现金 | 70240 | 10720 |
| 持仓 / 成本 | 300 / 30030 | 900 / 90090 |
| 交易费 | 30 | 90 |
| 分红净额 | 270 | 810 |
| 金融 facts / commands | 8 / 10 | 5 / 6 |

`workers.final`、`source_financial`、`restored_financial` 精确相等，包括双方全 facts/commands、确认 run/attempt、事实绑定的行动/guard 收据，以及策略固定修订 JSON/CSV 两导出；不是双方四导出，也不是全部运行扫描收据。

- JSON SHA256：`825c0a1de07aaf1a2db95767c0229398ebf7db13b4aee95a99dfada299f5b150`。
- CSV SHA256：`b46da17f032b728a0491322bb78ab6ee63043909a7c0e0846be3396d75910f73`。

四份完整指纹 `source_before/source_after/target_before/target_after` 一致：55 张 public 表逐表数量/内容哈希，列、约束、索引、函数定义与触发器；71 个 public 非内部触发器全部为正常启用 `O`；13 个序列的类型、起止/步长/缓存/循环、属主/ACL/owned_by，以及 last_value/is_called 状态一致。通用校验仅沿用已存在的等价 varchar 数组常量转型规范化，不宽松忽略其他结构差异。

序列不受 MVCC 快照保证，因此先确认两个 Worker 退出、同库其他连接归零并释放父池，再采集/备份；目标只在恢复工具退出后读取。四次指纹和双方只读金融复核均无变化。生产金融环境22源码及依赖锁与 Worker manifest 一致，规范化摘要仍为 `b1d23ed6b9c2f094e1b956089e486fb14315fd50e458dcffcbad6edb50b3a230`。

## 清理与日常边界

协调器确认两个数据库清理后，`14:52:08 UTC` 又独立检查两库名或 OID 命中数为0、对应会话为0，四个测试 PID 均不存在，磁盘备份 SHA 复算一致。保留可恢复归档和脱敏回执；删除的只是本轮创建的两个临时库，没有删原库、日常数据或旧证据。见产物内 `independent-checks.json` / `independent-cleanup-readonly.sql`。

日常库 `laicai_local_20261020` / OID648138 仍为0033。`14:49:11` / `14:52:08 UTC` 的只读摘要中，资料事实/收据数量与哈希、刷新元数据、190条日线、零账户/财务事实/用户发布、队列及研究 Worker PG presence 均保持；8000/API、研究 Worker、5173和PostgreSQL进程及创建时间未变。未尝试绕过既有重载策略阻断。

## 离线验证

- 定向582项通过：当前恢复四模块及分红 fixture/编排、Worker进程、旧新隔离库辅助工具；`artifacts/current-worker-restore-offline-20261020.xml`。
- 全后端 `-m 'not integration'`：10036通过、1326未选中、2个既有框架弃用警告，66.10秒；`artifacts/current-worker-restore-backend-20261020.xml`。范围与定向重叠，不相加，未选中不计通过。
- Ruff检查/格式579文件及 `git diff --check` 通过。本轮不改UI，未把历史浏览器或前端结果冒作本次重跑。

失败回归覆盖无开关无资源、固定端点/新产物、空目标与独立身份、原生工具输出/超时/退出/归档限制、末尾增长与晚到读取错误、指纹/金融差异、未知提交/连接/清理。嵌套未知异常会先转换成旧源库管理器可识别的顶层保库码，未知创建/清理不报告已删除。不使用强制断连、触发器绕过或替换旧数据库。

下一步单独验收当前非空估值与比较，尊重正常时点和实际封存价格；缺日线必须保留不完整状态，不补造曲线。
