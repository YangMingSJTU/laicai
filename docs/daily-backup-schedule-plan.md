# 本机每日备份计划

## 选择与产品边界

比较三种实现：研究Worker内执行会占用原扫描周期；新常驻进程增加维护；系统任务调用有限命令可以复用既有归档、周期判定及保留规则。采用第三种，不新增迁移或备份扫描器。

首版使用Windows当前用户的登录会话、最低权限，每日北京时间03:00触发。错过时允许系统稍后排队，不承诺立即补跑；未登录、关机或休眠时没有无人值守保证。[InteractiveToken说明](https://learn.microsoft.com/en-us/windows/win32/taskschd/security-contexts-for-running-tasks)、[错过触发的系统行为](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-startwhenavailable)。不启用自动失败重试、强制终止或因电池／空闲而中止；实际备份仍由有限CLI控制。

## 独立私密计划

计划目录与归档根必须分开。新计划创建新的私密目录，不接管已有普通目录。固定计划ID、当前解释器／工作区、代码和锁文件／构建指纹、归档根身份及实际数据库来源身份。凭据仅保存为当前用户DPAPI密文，不放入XML、命令参数、日志或API；不使用LocalMachine保护。[Windows用户加密说明](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)。这不提供同一受信用户／管理员的恶意篡改防护。

任务名称为独立的 `\LaicaiBackup_<32位ID>`。只创建新任务；后续查询核对唯一动作、触发器、用户和原参数，不强制覆盖同名任务。任务停用仅允许Settings/Enabled这一运行状态差异，其余XML身份仍严格核对。工作区或环境变化后重新明确规划，不自动执行旧归档代码。

任务执行原 `create(..., expected_source=...)`，在同一数据库快照连接内、任何归档stage之前重新匹配原来源。空归档根也不能因同名重建库而备份另一个目标。完整归档与保留清理结果分开：清理未知仍保留已核归档，并阻止自动下一次；缺少结束回执不构成活进程证据，显示运行必须核对原PID、出生时钟和程序身份。

## 使用

先按原[本地备份说明](local-backup-plan.md)配置并初始化归档根，再设置独立 `LAICAI_BACKUP_SCHEDULE_ROOT`。以下操作只管理明确指定的本机计划：

```powershell
backend/.venv/Scripts/python.exe -m laicai.platform.backup_schedule_cli plan --plan-root D:/local-state/laicai/backup-plan-current
backend/.venv/Scripts/python.exe -m laicai.platform.backup_schedule_cli install --plan-root D:/local-state/laicai/backup-plan-current
backend/.venv/Scripts/python.exe -m laicai.platform.backup_schedule_cli status --plan-root D:/local-state/laicai/backup-plan-current
backend/.venv/Scripts/python.exe -m laicai.platform.backup_schedule_cli remove --plan-root D:/local-state/laicai/backup-plan-current
```

`plan`默认关闭；`install`不等于完成备份。移除仅影响后续调度，运行／排队时拒绝移除，不停止进程、不删除归档或凭据。未知创建／移除不重建新请求；保留原私密记录，另行核查。已移除计划不能原地重启，重新规划使用新目录。

## 设置页

独立 `GET /api/v1/backup-schedule` 只读配置指定的目录和系统状态，拒绝浏览器传路径／任务名。不解密、不连接数据库、不安装任务、不备份、恢复或清理，也不逐包重hash所有归档。初次打开零请求，按钮明确核对，关闭取消读取；普通错误、撤权或非法DTO都撤下本次旧事实。

计划、下次系统时点、最近执行回执和最近归档记录分列。`not_due`不是新备份，旧成功不能掩盖后来的未知；`toc_only`只说明封存时归档目录已核，不表示本次重验或恢复演练成功。API配置目标哈希只用于匹配计划，不是当前SQL/OID证明。

## 验收范围

本模块已完成[有限验收](acceptance-backup-schedule-20261025.md)：当前0045自有源、两次真实按需任务、完整归档／恢复、正常API与四宽页面通过；原源码、归档、进程和两库清理分别核验。首探针及首完整链unknown保留，不改自然调度结论。

先验证纯协议、私密文件／来源绑定、故障与取消，再以新自有TEST库和随机自有系统任务做实际注册、按需触发、归档、再次not_due、只读页面、移除与独立恢复比较。按需触发只证明任务执行路径，不能证明已跨日自然触发。旧unknown不因后续重放或新实例通过改标；日常0033、现有API／Worker与凭据不切换。
