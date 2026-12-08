# M1 真实行情备份恢复验收（2026-10-11）

## 结果与范围

**通过。** 将已完成真实 ETF 采集与观察验收的专用 PostgreSQL 数据库备份至 custom archive，再恢复到全新专用库。恢复后全部 42 表及数据库结构一致；重新运行两次独立研究 Worker，行情、快照、观察和策略版本均未重复或改变，API 仍返回真实数据。

这是 M1 行情与自动观察的本机恢复演练。没有操作日常 `laicai_preview` 或全量测试库 `laicai_test_market20261011`，没有删除、降级、重置数据库或绕过不可变历史触发器。

## 环境与备份

| 项目 | 实际值 |
|---|---|
| PostgreSQL / 工具 | 本机 `127.0.0.1:15432`；`pg_dump` / `pg_restore` 17.11 |
| 角色 | `laicai`；密码只从本机忽略文件读入环境，没有输出或置入命令参数 |
| 源库 | `laicai_test_market_live20261011` |
| 新建恢复库 | `laicai_test_market_restore20261011`，`TEMPLATE template0`，恢复前无业务对象 |
| 当前 schema | `0017_comparison_reports` |
| 备份 | `artifacts/m1-market-live-20261011.dump`，240,823 字节 |
| 备份 SHA-256 | `ecebd5bda6c4e15fbf021f7cbcdf5a05e83ddac261fa39b9cd3ef7e354f56d39` |

执行前确认备份文件、恢复库和本记录均不存在，源库没有其他连接。源库具有 42 个 public 表、183 条日线修订、1 个日历快照、1 个数据快照、183 条快照日线关联、1 条观察、2 个研究任务和 1 个证券身份。源库在整个演练期间没有并发写入。

以下为本轮实际执行命令摘要。备份与恢复库现已存在；再次演练必须使用新的文件与数据库名称，不能覆盖或清空它们。

```powershell
# PGPASSWORD 已从本机密码文件读入环境，不打印。
.tools/postgresql-17.11/pgsql/bin/pg_dump.exe `
  --host=127.0.0.1 --port=15432 --username=laicai `
  --dbname=laicai_test_market_live20261011 --no-password `
  -Fc --file=artifacts/m1-market-live-20261011.dump

# 仅在确认目标不存在后创建全新空库，随后恢复。
.tools/postgresql-17.11/pgsql/bin/pg_restore.exe `
  --host=127.0.0.1 --port=15432 --username=laicai `
  --dbname=laicai_test_market_restore20261011 --no-password `
  --no-owner --exit-on-error artifacts/m1-market-live-20261011.dump
```

`pg_dump`、新库创建和 `pg_restore` 均退出成功。备份原件与恢复库保留，便于复核。

## 恢复后全量只读比对

为 `scripts/verify_restore.py` 设置两个不同的 libpq URL 环境变量 `LAICAI_BACKUP_SOURCE_URL` / `LAICAI_RESTORE_VERIFY_URL`，分别指向上述源库和恢复库。验证器以只读、可重复读事务检查全部表的排序后 JSON 行数与长度前缀 SHA-256，以及列、触发器、约束、索引、序列状态和函数定义。

实际输出为 `verified: true`、`differences: null`、`code: null`：**42 表全部相同，40 个非内部触发器相同，六类结构组件均相同**。

| 结构组件 | 恢复前后一致的 SHA-256 |
|---|---|
| 完整 schema（含序列状态） | `69b87eb63063233d2858484454835d6c209eb054b87790107195f432b8a47610` |
| 列 | `59a2ed347440f4e9b41d38fb6da32552f31438e1e9c1ac17167ba71cd087038c` |
| 触发器 | `aa54009690cda922c48ce58ce7e89b6cabfa4f34884d5be103b3c7e09b53bac7` |
| 序列状态 | `ebd6ccafe9f379b0b512ee39f8ee52251361e161799e1bd2d5612bf3bee0d4c6` |
| 约束 | `3501c4e21b70c53c934f171f758e6dbe7427641e3b9beff6be2f399b7121e7e0` |
| 索引 | `1038e06e8e5d63a0ddc55997287d680fba34bdd7a6bea80151b54dbb9e69c567` |
| 函数 | `f057f1f2eaf69f1b8c2c171513436112b7057b8a1ff9d8b9ec97b2e75351c7ae` |

验证器仅将 pg_dump 重解析引起的等价常量数组 varchar→text cast 分布形式进行严格归一化，没有忽略 CHECK、触发器、索引谓词或函数定义。

## 恢复库运行复验

恢复库日历取得时间为 `2026-10-11T06:34:22.388490Z`。复验前系统时钟 `06:39:32.967621Z`，缓存年龄约 311 秒，未到 12 小时刷新间隔；无需再次访问上游源。没有额外手动 BaoStock 连接。

仅设置 `LAICAI_MARKET_LIVE_E2E=1` 和指向**恢复库**的 `LAICAI_MARKET_LIVE_DATABASE_URL`，清除全量合成测试数据库变量，再执行：

```powershell
# PYTHONPATH 包含 backend/src、backend/tests 和 scripts；URL 留在环境。
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_market_live.py -q
```

实际结果：**1 passed，2 条第三方弃用提示，3.86 秒**。这一个测试完成：

- 两个独立进程各运行 `laicai.worker --research-only --once` 并正常退出。
- 读取恢复后的真实 PostgreSQL 数据，核对全部应有交易日期，以及 MA5/MA20 的 Decimal 复算结果。
- 两次运行后日线修订、日历、快照、关联、观察和研究任务数量相同。
- 真实 API 路由（TestClient）返回已验证证券身份、真实行情和相同 `view_context`；采集为 configured、Worker 为 online、就绪接口 collection_enabled=true；simulation_enabled=false。

复验后再次对源库与恢复库完整只读指纹比对。**源库全部 42 表与 schema 指纹保持不变；恢复库 41 表的完整行指纹保持不变。** 唯一表内容变化是 `platform_metadata.market_worker_last_scan`，符合两次 Worker 扫描。结构中的列、40 个触发器、约束、索引与函数仍完全一致；只有队列工作进程序列 `procrastinate_workers_id_seq` 从 2 自然推进至 4，其他八个序列未变。运行后的 schema 总摘要随该序列状态变为 `a4c8c0a1d90b4ddd263eb82abeee3d377081741fe545e9ca51ff8bffeae1918c`，不是恢复失败或结构漂移。

关键不可变事实在备份、恢复及两次进程复验前后均保持以下行数和指纹：

| 表 | 行数 | SHA-256 |
|---|---:|---|
| `bar_revisions` | 183 | `174a334876e68b7069b70d2b9c70bf991d13da95fda2cb50da47c3d660d87f90` |
| `calendar_snapshots` | 1 | `f59a9f2fff5dbebd30ad7346d958989e9ccf94e823743f883a76c4938569cd5c` |
| `data_snapshots` | 1 | `58e7e9c4b6014d9be167842fe1dccf5b50bb91760e0825cc29dd45df05ce4b61` |
| `snapshot_bars` | 183 | `3981c3f8f5b043cce252970048602c7056d44faa2f790f856f43b88039224505` |
| `observations` | 1 | `7a6267b293d1aaca0baf279965535ed651186d5ef29f13ac5b0b3475f8a5d8fa` |
| `research_attempts` | 1 | `91af6a4c11a42ac63d0b2cb6f564e4a025d63f29c82219234d56b57e8f357540` |
| `strategy_versions` | 1 | `45ec50fcd345112e10f58735f9b0a5dd1452030c5f0ad98ace669f0a1972de06` |

结束时源库、恢复库均无其他存活会话，未留下后台 Worker。

## 验收边界

本轮证明该真实 ETF 已有行情/观察历史可以完整恢复并经当前研究 Worker、API 再次读取，不证明跨日连续采集、网络中断重试、跨年日历更新、浏览器视觉效果或公开部署恢复。模拟、公司行动、账户账本在此库均没有业务数据；空表结构匹配不能替代相应业务恢复验收。两个提示来自 Starlette/httpx 和 anyio 测试兼容层，不影响本轮通过结果。
