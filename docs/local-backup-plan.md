# 默认关闭的本地备份与新库恢复

## 范围与选择

本模块提供一次性命令，不新增常驻服务、数据库迁移或浏览器写入口。最初有限恢复实证为 `0043_security_audit`；当前代码跟随 `0045_stock_cash_evidence` 的69表／106保护／13序列校验，不把原0043或0044恢复证据改标为0045。不会升级、重启或接管日常0033及其它保留库。

| 方案 | 优点 | 代价与结论 |
| --- | --- | --- |
| 放入研究 Worker | 复用进程 | 原生归档会占用串行扫描，影响原60秒循环；不采用 |
| 独立备份常驻进程 | 调度独立 | 增加服务、重启和监控负担；自用首版不采用 |
| 系统计划调用有限 CLI | 不改原 Worker，便于手动演练 | 需显式配置系统计划；原有限备份验收未安装，后续实现见下文 |

后续独立[每日计划模块](daily-backup-schedule-plan.md)调用同一有限备份写者。计划按北京时间03:00触发，仍保留显式 `--once`。命令检查本周期是否已有完整归档；错过一次只补当前备份，不伪造过去日期。手动及升级前完整备份也满足当日条件。原计划、实际归档和成功恢复分别记录。

## 归档协议

先显式创建全新私密绝对目录，拒绝接管普通现有目录。Windows校验当前用户独占DACL和文件身份；Linux要求目录0700、文件0600。拒绝软链接、junction和多硬链接，不修改父目录权限。

根目录锁保证同一归档根只有一次写操作。每次先写 `.partial-<随机ID>/started.json`，完整校验后才原子发布为 `<随机ID>/`：

- `database.dump`：PG17原生custom归档，实际数据而非SQL脚本占位。
- `application.zip`：当前后端、迁移、锁文件、已有前端dist及配置模板；内部逐文件大小和SHA清单。不含依赖目录、测试产物或私密guard文件。
- `configuration.json`：非密钥开关、所需密钥名称、工具版本及资源缺项。
- `logical.json`：同一导出快照内全部public表行数/摘要及结构、启用保护和序列定义摘要，不保存原始业务行。
- `started.json`、`manifest.json`：原始身份、时钟、版本和四资源的实际字节/SHA。

数据库身份来自实际集群system identifier、数据库OID和名字，不把配置URL哈希当实际连接证据。每个根只保存同一源库；换库使用另一新根。

首版只接当前应用的public结构，含锁定任务队列的三个原有自定义类型及其定义指纹；额外用户schema、扩展、视图、大对象等未覆盖资源直接拒绝，不给部分校验贴完整恢复标签。连接角色需具备原数据读取和`pg_control_system()`权限；恢复另需创建数据库权限。工具不自动授权或创建全局角色。

源RR只读事务导出snapshot，保持连接直至 `pg_dump --snapshot` 完成；逻辑行校验与归档共享该快照。[PG17允许并发一致备份](https://www.postgresql.org/docs/17/app-pgdump.html)，但序列状态不具有同样的MVCC语义。因此在线备份不宣称序列值与行快照同刻，也不停止行情写入者。

原生进程有限输出、有限归档大小和限时退出，只保输出大小/SHA，不保原始诊断。SQL设置单语句/锁超时和总预算检查；同步驱动不是硬网络墙钟保证。退出或清理未知时保留原件和启动记录，禁止自动当成失败重试；确认失败也保留partial，不自动删除。

数据库行字节计数在驱动接收后执行，不是驱动接收量或峰值RAM的硬限制。本次自用有限恢复不冒称资源受限、恶意超大数据库或PRD整体性能验收。

## 保留与恢复

默认保留30天；仅选择已完整验证、完成时间严格早于截止的本工具归档，并始终留下最新一份。只删除重新验证的固定文件，不递归清扫目录，不删除partial、恢复记录或外来文件。清理不确定独立报告，不能否定已封存归档或冒称清理完成。

`pg_restore --list` 只证明目录可读，manifest固定标为 `toc_only`。真正恢复需要当前后端/锁文件版本匹配、归档完整、显式独立管理连接，且实际角色与原角色名一致。[原生恢复必须显式选择数据库](https://www.postgresql.org/docs/17/app-pgrestore.html)，不能只设置PGDATABASE后误把生成SQL当恢复。

恢复只创建全新 `template0` 随机目标，TEST源保留独立test名字段；不接受已有目标，不使用clean/create/disable-triggers，不强制断连。开始记录先固定ID，未知CREATE仍可按原ID核验。实际OID/owner/marker与空库检查后，保持只读目标连接覆盖原生恢复，阻止普通DROP/RENAME；不声称抵抗管理员force。

原生恢复使用单事务并遇错停止，之后新RR事务核验当前69表、结构、106正常启用保护及13序列定义；原0043验收保留其66表／100保护范围。目标在任何结果下保留；产品命令不删除它、不迁移、不启动API/Worker、不重写财务历史、不授予来源或金融权限。独立测试停止写入者后另核完整序列状态，不能借此给在线备份作更强保证。当前0044的[部分成交恢复后复查](acceptance-current-worker-partial-backup-20261024.md)另有新自有实验，不升级旧证据。

## 使用与未包含资源

默认 `LAICAI_BACKUP_ENABLED=0`。启用需要显式 `LAICAI_BACKUP_ROOT`、`LAICAI_BACKUP_PG_BIN_DIR`；创建备份另需 `LAICAI_DATABASE_URL`，恢复另需指向`postgres`库的 `LAICAI_BACKUP_RESTORE_ADMIN_URL`。不要把密码写在命令参数或报告中。

```powershell
backend/.venv/Scripts/python.exe -m laicai.platform.local_backup_cli init
backend/.venv/Scripts/python.exe -m laicai.platform.local_backup_cli --once
backend/.venv/Scripts/python.exe -m laicai.platform.local_backup_cli create --reason pre_upgrade
backend/.venv/Scripts/python.exe -m laicai.platform.local_backup_cli inspect --backup-id LOWER32HEX
backend/.venv/Scripts/python.exe -m laicai.platform.local_backup_cli restore --backup-id LOWER32HEX --new-empty
```

升级前备份必须在替换旧应用文件、迁移数据库之前运行。旧版本元数据可保留用于审计/保留期，不代表当前运行时支持旧schema或自动执行归档代码。

本包没有 `.env`、口令、数据库全局角色、实际运行镜像或完整离线依赖；Dockerfile/Compose只是模板，不宣称可由该ZIP直接构建镜像。需另行保管密钥及运行环境。现金来源保护许可绑定原库/OID/本机文件身份，复制文件不能重建信任。系统任务配置与设置状态的后续实现见[每日计划模块](daily-backup-schedule-plan.md)；跨天实际调度、镜像归档、TLS、凭据轮换及完整T20仍须独立验收。
