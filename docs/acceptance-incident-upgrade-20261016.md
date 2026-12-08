# 0028→0029 备份副本升级与金融历史保持

日期：2026-10-16。结论：当前非空TEST账户链的备份恢复副本，正常升级0029后保留原历史；原源库仍0028，未升级日常库或重启服务。本单元不开放真实模拟，也不完成服务器备份交付。

## 实际执行

root完整审读辅助生命周期、保护测试与PG用例后，在私密环境下执行；不输出连接URL或口令。

| 检查 | 结果 |
| --- | --- |
| 生命周期与失败安全纯测试 | [53通过](../artifacts/incident-upgrade-support-final-20261016.xml)，0.57秒；不连接数据库/启动子进程。 |
| 实际备份、恢复、正常迁移及导出 | [1通过](../artifacts/incidents-upgrade-restore-pg-20261016.xml)，5.51秒，0跳过；阶段及安全摘要写入XML属性。 |
| 源与升级副本表数 | 原源库/恢复0028均45表；升级副本47表，只有两张平台表新增。 |
| 保护触发器 | 原44个保留且正常启用；新增5个，总49个非内部触发器。内部FK触发器另逐定义核验。 |
| 旧数据/结构/序列 | 除`alembic_version`正常从0028变0029外，44个旧业务/队列表内容及所有旧列、约束、索引、函数、序列与队列类型保持；新平台表为空，新序列未调用。 |
| 金融导出 | 账本JSON/CSV、固定比较JSON/CSV共四份，副本升级前后与原manifest封存哈希一致。 |

备份302,786字节，SHA-256为`c38bfc2af761add0ca6d7801b73f36e14bbea79c3f1be9af121a7ddbb8bdd980`。这是本次pytest管理的临时备份文件，不是30天保留的日常备份；旧manifest、baseline文件逐字节不变。

## 保护范围

源连接限定`postgresql+psycopg`、角色`laicai`、127.0.0.1:15432及精确保留TEST库名，禁止URL选项；actual连接身份再次核验。源端仅指纹、catalog及健康SELECT，未执行金融导出中的行锁、播种或迁移。当前代码在源0028正确返回schema_pending，不猴补版本门禁。

新随机自有库由空库开始，实际`pg_dump -Fc`、单事务`pg_restore`，先逐表/结构核对原样恢复，再显式正常迁移0029；不能复用“先迁移空库”helper默认，也不使用`--clean`、`--disable-triggers`、副本角色或版本标签改写。金融导出只在副本运行，保留原SELECT FOR UPDATE语义，不能称其为RR/只读投影。

建库、迁移前后及清理均核对精确name/OID/owner/随机COMMENT。标识不足或不匹配时保留副本报错，不猜测删除，不强制断连。工具子进程隐藏、有时限、静态错误、凭据仅私密环境；清除libpq重定向参数，采集/监测开关关闭。测试结束仅删除本次自建数据库，可由保留源及备份重建；源完整指纹、原文件保持。

## 复验与限制

入口为`backend/tests/test_incident_upgrade_restore_pg.py`；需显式`LAICAI_INCIDENT_UPGRADE_ACCEPTANCE=1`、`LAICAI_E2E_DATABASE_ISOLATED=1`与上述私密`LAICAI_TEST_DATABASE_URL`。默认跳过，不把该门禁推广为日常数据操作许可。

未启动API/Worker、未访问provider、未向日常库导入TEST账户。新副本就绪只证明0029结构和旧金融保持，不代表独立异常监测或业务队列持续运行。日常库升级0029仍需另行获准、先备份及正常服务切换；当前原8000/8037仍装载0028，见[运行记录](local-daily-service-upgrade-20261011.md)和[观测单元](acceptance-incident-observations-20261016.md)。
