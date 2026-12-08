# 基金现金恢复自然到期验收

当前状态：按本方案在北京时间2026-10-24原00:05执行的自然成功分支已[有限验收](acceptance-fund-cash-recovery-natural-20261024.md)：正常Worker一次消费、来源发布成功及独立重启未重复，原件和资源清理已独核。下文保留原准入窗口、预算与准备证据，不重标成新时窗。仅使用新建自有TEST库，日常0033不变；第二个普通到期、多日、失败／unknown自然分支和恢复后TCP／页面仍不由本次证明。

## 路径选择

比较两条可行路径：CLI 消费后重启 Worker，接线较少、执行效率高，但只能证明 CLI 消费；由正常 Worker 到期消费再独立重启，需要受控时窗和来源预算，但直接覆盖现有后台架构及目标。两者均复用正常共享检查、无需迁移或兼容层；采用后者，保留错过窗口或退出未知时不通过的风险。

## 显式入口与真实时窗

```powershell
backend/.venv/Scripts/python.exe scripts/accept_fund_cash_recovery_pg.py --run --natural
```

只在距下一严格16:05 UTC／北京时间00:05的90–120秒内准入。其他时间返回 `outside_window`、退出2，且在端口检查、目录、凭据或进程分配前拒绝；这不是验收成功。按2026-10-23的下一边界，入口窗口为当日16:03:00–16:03:30 UTC，目标为16:05 UTC／10月24日00:05北京时间。错过后不补跑旧目标、不回填审批时间，也不修改生产时钟或计划。

入口新建 PostgreSQL17.11 实例和所有权核验后的随机 TEST 库，正常迁移至0042／65表／97保护／13序列。原 `--run` 的七项事务／ASGI模式及 `--run --process` 的到期前模式保持独立，原120秒终端期限不变；新自然模式的 pytest 单独有300秒上限，用于下述准备、真实等待、有限运行和清理。

## 执行和预算

1. 正常 `sweep` 通过仅测试回调留下真实Started／pending及原继承guard子进程；原父退出23、持锁预览被真实CLI拒绝、原子句柄确认退出0后，执行正式preview/apply。必须保存原 `approved_at < T`、预览／许可的 `next_attempt_at == T`、CLI原正文和准确退出。
2. 准备阶段最多60秒，且止于T前5秒；不启动等待型Worker。控制器仅按真实UTC等待原T，另用120秒单调期限约束等待。到期后先保存只读due投影和完整停止态基线；等待或时钟异常不转换为成功。
3. 第一正常 `--once --research-only` Worker最多65秒，完整保留生产来源50／55秒预算与原Job退出核验；来源和退出明确后才启动独立第二Worker，最多20秒。不追加第三轮，整个Worker及取证阶段共用90秒期限；预算不足不能截短合法来源任务以获取绿测。

仅开启现金来源gate；不启动API、浏览器、交易许可或第二常驻后台。`scan=returned`没有生产者原返回载荷，不能当Worker自报not_due。

## 必须保存的证据

原Started／Rearm完整两行保持；到期首轮仅追加一次Consumed和一个新Started，journal为2→4→4。消费、新attempt及pending／终态的ID、摘要和时钟必须互相绑定。读取 `load_read_projection().last_request`，不把当前链尾恒空的 `current.consumed` 当消费不存在。

若正常采集成功，新库来源两表0→1且双锚、原payload／来源时钟、登记时点和下一严格00:05计划相符。若明确失败，来源表仍为空，新三键必须为本轮完成的闭合失败及从完成起算15分钟退避；可证明许可消费，但不能称来源成功或仅凭失败断言请求已发往上游。来源、COMMIT或清理未知，即使Worker退出0也保留库和guard，不算通过。

各数据库写进程停止后保存全65表、97正常启用保护及13序列定义／状态。首轮仅允许metadata、journal和成功分支的两来源表变化；第二轮仅允许16个扫描记录、独立registered-scan时钟和每轮一个Worker-ID分配。新旧完整三键、来源和消费事件在重启后固定。两个永久guard分别绑定原行，鲜开独占核对后，使用同一原生句柄有界读取；关闭未确认不能被成功摘要覆盖。

最后以原request执行正式result，仍只确认原许可。自建库删除后，另核名／OID／会话不存在、系统库集合保持，再smart停止原实例；数据目录和guard永久保留。未知退出不强制断开、不重设认证，也不采用端口占用者。

## 已执行的准备检查

入口／控制器／两个分支的纯检查组合213项通过，其中128项为新窄oracle；这些是合成停止态输入，不是自然执行。初始26项入口红测及独立审查的2项真实回归失败均保留，后者修复了目标变量被凭据流覆盖、独占句柄期间路径重开的脚手架问题。

最终冻结脚本的独立进程已确认当前时窗外退出2且无新实例，见 `artifacts/fund-cash-recovery-due-outside-window-final-20261023.json`，此前探针原件另保留。原生Windows读取另有1项实际通过，两份原guard的鲜开、同句柄读取、关闭及随后原件哈希匹配；原件为 `artifacts/fund-cash-recovery-guard-read-1a03bfa43ca04769af908591669f8d59/receipt.json` 和 `fund-cash-recovery-due-guard-os-20261023.xml`。该项没有数据库、子进程、来源网络或Worker，不拼作自然到期证明。

最终后端非集成19266项通过、1451项未选中，脚本217项通过；213项组合纯检查包含其中，不相加。两条原Starlette弃用警告保留，原生guard单独运行还有一条原record_property格式警告。Ruff及870个Python文件格式检查、`git diff --check`通过。原七项事务／ASGI模式在最终runner另一个新实例完整重跑通过，原pytest退出0、七个自建库名／OID及会话已核验清理、实例smart停止；原件为 `artifacts/fund-cash-recovery-cluster-8d4b8b150dbb4d7fbe93b8df4c661d1b/`。其合成业务时钟与自然模式仍不混用。到期前模式的本轮另一次实际重跑也通过，目录后缀为 `b7cc79ab5cd541ccb0ce1a831957c1ed`，它是凭据流变量修复前的独立快照，不当作最终自然模式证明。

后端、脚本和213项组合末轮原件为 `artifacts/fund-cash-recovery-due-backend-final-20261023.xml`、`fund-cash-recovery-due-scripts-final-20261023.xml`、`fund-cash-recovery-due-offline-final-20261023.xml`；源码冻结与准备汇总为 `fund-cash-recovery-due-source-freeze-20261023.json`、`fund-cash-recovery-due-preparation-20261023.json`。生产逻辑、前端、依赖和迁移均未改，不重跑或重标旧页面截图。

本切片不证明第二次普通到期、多日常驻、TCP／UI链路、备份恢复或非空金融处理。实际运行后应另写验收记录、核对原始终端结果，再勾自然到期待办；本方案的准备检查不能代替该动作。
