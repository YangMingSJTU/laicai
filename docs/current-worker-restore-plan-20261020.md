# 当前版本非空链备份恢复验收方案

## 方案取舍

目标是证明当前 `0034_stock_distribution_queries` 的真实 PostgreSQL 备份能恢复完整非空事实链，不是验证旧库升级。

| 路径 | 复用与风险 | 决定 |
| --- | --- | --- |
| 扩展旧恢复验收器 | 少量编排可复用，但入口绑定旧版本、保留库和升级步骤，容易混淆本轮权限与版本 | 不选 |
| 新增当前版本测试编排 | 复用通用只读指纹与已验收 Worker 分红链；单独约束空恢复目标、工具和资源生命周期 | 采用 |

所有新增实现仅位于 `backend/tests/`，不改金融算法、日常服务入口或迁移。先完成离线回归与独立读审，再进行一次实际隔离验收。

## 执行与成功条件

1. 新建随机、具有专属所有权标记的 `laicai_test_process_*` 源库，正常迁移到当前结构。
2. 复用 T18B：两次实际 Worker 运行共享最多 90 秒预算，完成策略和基准双方原订单确认、分红三阶段及重启幂等。
3. 确认两 Worker 退出、同库其他连接归零，释放父连接池，采集 55 张业务/版本表、结构、保护触发器及序列定义/状态指纹。序列非 MVCC，不能仅凭只读事务代替停写。
4. 固定 PostgreSQL 17.11 `pg_dump -Fc` 生成新 `backup.dump`。不覆盖旧产物；压缩归档验收上限 32 MiB，并在生成期间轮询超限。
5. 另建随机 `laicai_test_restore_*`、`template0`、零 public 表的目标库。不先迁移，不使用 `--clean`、`--create` 或禁用触发器；单事务恢复。
6. 校验目标实际身份不变且与源库不同；逐项比较全表/结构/保护/序列指纹、双方金融链、策略固定修订 JSON/CSV。保留原描述符和上下文，不按恢复物理库名重写历史。
7. 恢复后的金融读取前后、源库备份/恢复前后均应无变化；关闭连接并仅删除本轮拥有且身份吻合的两个测试库，另行核验资源已消失。

每次原生工具采用固定本地路径、最小环境和直接句柄，版本检查 5 秒、备份/恢复各 45 秒整体预算；只持久化有界输出摘要，不保存 stderr 原文。未知退出、提交、连接释放或目标清理结果必须失败并保库；嵌套未知异常需要转换为旧源库管理器可识别的顶层保库码。

## 显式入口

设置 `LAICAI_CURRENT_WORKER_RESTORE_ACCEPTANCE=1`、`LAICAI_CURRENT_WORKER_DIVIDEND_ACCEPTANCE=1`、`LAICAI_E2E_DATABASE_ISOLATED=1`；私有 `LAICAI_CURRENT_WORKER_RESTORE_TEST_ADMIN_URL` 只允许 `127.0.0.1:15432`、`laicai` 和逻辑占位名 `laicai_test_current_restore_admin`。密码不进入参数或产物。

```powershell
.\backend\.venv\Scripts\python.exe -B backend/tests/current_worker_restore_acceptance.py --once
```

产物独立保存到 `artifacts/current-worker-restore-<UTC>-<uuid>/`。缺少显式开关、普通导入、`--help` 和常规 pytest 均不创建数据库或 Worker。

## 边界与后续

本轮不触碰日常 `0033` 库/API/研究 Worker，不升级保留库，不授权真实模拟，不启动恢复后的 Worker/API/UI，不产生外部采集。日线缺口不补造；本次不代表非空拆股、多日估值对比、完整披露覆盖或非空独立查询历史恢复已完成。实际验收结果另记，不将此设计或 mock 成功当作运行证据。
