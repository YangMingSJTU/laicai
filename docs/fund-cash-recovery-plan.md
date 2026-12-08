# 基金现金核查安全恢复方案

恢复只为已确认结束的旧执行安排下一次正常核查，不猜测丢失的来源结果，不把旧 `unconfirmed` 改成成功或失败。选用“持久尝试记录＋子进程继承的保护句柄”，继续沿用单后台进程与现金核查物理租约，不增加常驻服务。

## 方案取舍

| 方式 | 可行性与效率 | 约束与架构适配 | 变化风险 |
| --- | --- | --- | --- |
| 原父进程内确认 | 最少代码，无迁移 | 可用原句柄，但父进程重启后无法恢复 | 范围不足，适合进程内诊断 |
| 持久PID与完整启动凭据 | 可跨进程，工作量较大 | 需处理PID重用及启动后登记前的崩溃窗口 | 多种OS时钟与启动阶段较复杂 |
| 持久尝试与继承保护句柄 | 可跨进程，中等工作量 | 适合单机；启动前登记，恢复时核验同一文件对象 | 依赖受信本地文件系统，丢失证明时拒绝恢复 |

采用第三种。它不依赖仅凭PID、等待90秒、空闲数据库租约或“最新存在收据”来推断原执行已结束。

## 进程退出证明

每次尝试先新建独占guard文件并刷新内容，再将尝试UUID、实际数据库名与OID、原三键摘要、旧来源双锚／ordinal及guard身份在同一事务提交。此后才能启动采集子进程。

子进程只显式继承该guard，在任何来源或运行时导入前验证文件身份、内容摘要和主机绑定，并将原始句柄保留到OS进程退出。父进程清理只关闭自己的引用。Windows采用NTFS独占打开的同一文件对象；[官方句柄继承说明](https://learn.microsoft.com/en-us/windows/win32/sysinfo/handle-inheritance)与[文件共享规则](https://learn.microsoft.com/en-us/windows/win32/fileio/creating-and-opening-files)是实现依据。Linux使用同一open-file-description上的flock，不能显式 `LOCK_UN`，否则会同时释放子进程的锁；见[Linux flock手册](https://man7.org/linux/man-pages/man2/flock.2.html)。显式句柄白名单遵循[Python subprocess文档](https://docs.python.org/3/library/subprocess.html)。

恢复必须fresh-open原guard并取得独占访问，再核对主机、设备／文件ID和内容。文件遗失、被替换、符号链接／junction、硬链接、远程或未知文件系统均拒绝，不重建证明。它是受信本机执行协议，不是针对恶意管理员或克隆主机的安全认证。当前来源不创建后代进程；将来若引入外部解码器或子采集器，必须重新证明整个执行树的保护范围。

## 恢复许可与正常消费

独立CLI的 `preview`、`apply`、`result` 已接运行库；页面仍只有GET重读。预览只在原三键、旧来源头、数据库与退出证明完全匹配时形成，最长60秒有效，且不能跨过计划时点。确认使用显式request UUID，COMMIT未确认时查询原请求结果，不能重做一份授权。

`0042_fund_cash_recovery` 新增一张只追加的尝试事件表，分别记录 `started`、`rearmed`、`consumed`。完整前驱摘要、连续序号及唯一后继封闭事件链；写后重读原头，拒绝部分消费。恢复只追加下一严格北京时间00:05的单次许可，旧三键保持 `in_progress`、原完成时间和原next仍为null；旧未知结果不改。正常Worker到期时，在同一事务消费许可、创建新尝试并写新三键，然后才采集。

apply与consume均须取得现金物理租约，并按原publisher顺序锁定510300目录行，再重验权限、最新来源双锚／ordinal、原三键和事件头。旧父进程的quarantine不会解除；它必须在消费授权前拒绝，不能先消耗许可再抛旧异常。由核验后的新父进程执行未来核查。

若原成功已经完整原子提交，保留其原收据和完成时间，不再授权。部分状态、错锚、新来源头、未知退出或缺失证明继续阻断。公开状态现采用严格v2与独立recovery对象，同时说明“旧结果未确认”和“已安排未来核查”，不把授权时间冒充来源完成时间。读取仍不核验当下guard或执行条件；当前状态与同页展示见[独立验收](acceptance-fund-cash-recovery-status-20261023.md)。

## 本机使用约束

默认guard目录是仓库 `.local/fund-cash-guards`，与终端工作目录无关；可用 `LAICAI_FUND_CASH_GUARD_DIR` 指定持久本地绝对路径。Worker与恢复CLI必须使用同一个目录。文件永久保留，不能按临时文件清理，也不能用空目录替代丢失的退出证明。没有对应Started／guard的旧未知记录仍拒绝恢复。

在明确的当前结构目标配置 `LAICAI_DATABASE_URL` 后，先预览，再以自己的32位小写UUID确认；不要原样使用占位符。preview／apply要求现金来源开关严格开启；result允许开关关闭时查询原意图。

```powershell
backend/.venv/Scripts/python.exe -m laicai.market.fund_cash_recovery_cli preview
backend/.venv/Scripts/python.exe -m laicai.market.fund_cash_recovery_cli apply --token TOKEN --request-id LOWER32HEX
backend/.venv/Scripts/python.exe -m laicai.market.fund_cash_recovery_cli result --request-id LOWER32HEX
```

`rearmed`只确认原恢复意图已经提交，不表示当前来源就绪、旧结果已查明或新采集已完成。busy退出0也不是授权成功；已知拒绝退出2，未知结果退出3。没有force、HTTP写接口、生产时钟覆写或解除旧父进程quarantine的入口。

## 分层验收与剩余工作

Windows原生保护对象的3项实际测试已通过，覆盖父引用关闭、父进程正常退出和异常退出。带guard的一次正常真实来源采集通过，原报告83／67页、来源时间和双锚保留；原进程退出后可重新独占原guard。二者没有使用数据库或Worker，不作为完整恢复链路证明。

持久层、CLI和Worker共享到期检查已接线。两轮各6项实际PG测试通过，分别覆盖许可／单次消费、忙锁与过期、COMMIT应答丢失、不可变保护与数据库时区、部分消费回滚、并发确认。末轮在来源准入后重采审批时钟的修复代码上重新执行，过期预览不会因慢校验获准。每例正常迁移的新库均为65表／97保护／13序列；12个库的名、各自实例内OID与会话已独立核验不存在，两实例smart停止且原进程退出0。数据目录和18个guard文件保留，两个临时凭据文件均已删除。

后端阶段末轮原件位于 `artifacts/fund-cash-recovery-cluster-844a74a11f95448294d041cfefd9fc93/` 的 `receipt.json`／`junit.xml`，首轮目录后缀为 `4c93c8de757e410493a16c8937b3c6c3`。该PG阶段使用合成来源与时钟，直接调用正常共享到期检查，不启动Worker、API或来源子进程。其后严格v2状态与同页计划已[独立验收](acceptance-fund-cash-recovery-status-20261023.md)：另一个新实例7项PG含8阶段正常GET路由的ASGI读取、原正文跨栈及同构建四宽20项通过。实际CLI与两次到期前正常Worker已另以新自有0042资源[通过验收](acceptance-fund-cash-recovery-process-20261023.md)，原pending／许可保持；自然到期、一次消费和消费后重启仍待完成，分层结论不能相互替代。

该独立进程单元可用 `backend/.venv/Scripts/python.exe scripts/accept_fund_cash_recovery_pg.py --run --process` 重跑。它只在距下一原计划严格大于180秒时开始，进程共用90秒期限；原 `--run` 仍运行事务／ASGI七项。仅创建新自有TEST库，不读取或升级日常库。原生退出或提交未知时保留库与guard，不强制清理。首轮失败和全新资源成功原件分别保存；实际采集CLI的not_due与Worker扫描returned严格区分。

下一[自然到期验收入口](fund-cash-recovery-natural-plan-20261023.md)为显式 `--run --natural`，只在原16:05 UTC前90–120秒分配新资源。工具、两个终态分支核验器和实际Windows同句柄读取已检查；真实到期消费仍未通过。该新模式另有有界准备／控制器等待／Worker65＋20秒及总90秒，不提高原两种模式的120秒期限；错过窗口不能回填审批或改钟。

最终后端非集成18904项通过、1447项未选中；414项恢复相关检查包含其中，不另相加。脚本179项通过，前端7163项通过／25项条件跳过并构建成功；ESLint、Prettier、Ruff及857个Python文件格式检查通过。当前浏览器与启动检查同步0042；旧实际0041／0040证据不升版。首轮全量因当前测试工具仍固定0041而失败，原回执保留；修复当前版本边界并新增恢复表稳定／空表约束后完整重跑通过，没有跳过失败项。

后端末轮原件为 `artifacts/fund-cash-recovery-offline-final-current-20261023.xml`，相关检查与脚本分别为 `fund-cash-recovery-related-final-20261023.xml`、`fund-cash-recovery-scripts-final-20261023.xml`。前端本轮仅同步预期schema，未改页面几何；新构建入口为 `index-B1oFHL-1.js`，没有据旧四宽截图声称新恢复界面已交付。

上述后端阶段汇总与源码／回执哈希见 `artifacts/fund-cash-recovery-final-checks-20261023.json`。当前独立recovery投影已保留原三键语义，HTTP一次切换严格v2；已登记许可的时钟状态不是退出、Worker在线或当前可消费性的证明，读取不重新探测guard。

日常0033库不升级或重载。本轮只读检查发现此前记录的六个进程及8000／5173／15432监听均已不存在，未自动启动它们；新结构测试只使用新建自有TEST资源。
