# 本机敏感操作记录

当前为默认关闭的可选模块，已通过[首版正常服务链路](acceptance-host-journal-20261027.md)、[三类导出扩展](acceptance-domain-export-journal-20261027.md)、[计划按需实际执行](acceptance-schedule-run-journal-20261027.md)、[私有候选文件登记](acceptance-private-candidate-journal-20261027.md)和[Worker控制CLI记录](acceptance-worker-control-journal-20261027.md)有限验收。与数据库中的业务操作／登录记录分别存储和阅读，日常服务未自动启用。

## 初始化与启用

选择一个新目录，父目录须已存在。记录目录不能与静态资源、备份归档或计划目录重叠；项目内部只允许放在 `.local/`。目录由当前 Windows 用户独占，不接管、修复已有目录。

```powershell
uv run --project backend python -m laicai.platform.host_journal_cli init --root D:/local-state/laicai/host-journal-current
$env:LAICAI_HOST_JOURNAL_ROOT = 'D:/local-state/laicai/host-journal-current'
```

在需要登记的 API／CLI 启动环境中设置同一个值。未设置时关闭，不创建文件或数据库记录。设置页的“本机敏感操作记录”显式展开才读取；也可独立读取：

```powershell
uv run --project backend python -m laicai.platform.host_journal_cli read --root D:/local-state/laicai/host-journal-current
```

## 记录范围

覆盖 API 接受的白名单配置摘要、手动备份创建／归档检查／新库恢复、计划准备／安装／移除／实际运行、已绑定回测／预测／账户账本／比较报告的 JSON／CSV 文件准备，以及私有候选资料包CLI文件生成、Worker控制票据准备与原停止完成结果观察。普通浏览和状态查询不制造操作。外部配置编辑、口令轮换、Worker实际启动／生命周期和API控制仍未覆盖；03:00自然触发及多日运行仍待验。

候选文件登记保持原CLI参数，通过同一环境变量启用。stdout仍只输出status／candidate_id，登记提示独立写stderr；登记失败不删除文件或重做导出。页面只说明私有工程候选文件和原收据元数据，不提供HTTP下载或授予金融用途。四个源时点来自原读取与文件收据；载荷核验时点早于receipt写入及最终重开，不是完整写入完成钟。

新备份计划使用v2，在正常`plan`时冻结当前记录配置：关闭、已配置或配置未确认。Windows Task通过显式参数使用冻结目录，不继承当前终端环境；随后修改环境变量不会改写已有计划，需要重新准备计划。不自动升级旧计划。设置页只披露配置状态，不能据此推断任务运行或登记成功；实际结果在本机记录中展开，未到期明确表示本次未新建归档。坏登记配置或登记失败不反转原备份结果、不补跑。

预测记录绑定当次选择的评估、as_of和读取上下文摘要；账本绑定已核验的账户修订及ledger_id；比较绑定所选固定报告和区间。历史比较仍明确标注非当前结果，登记不替它获得新鲜度或许可。页面换对象、隐藏或撤回许可后取消所属下载读取，不自动重试或发起迟到下载。

每次操作独立保存开始和完成原件。业务结果与登记状态分别显示；登记故障不重做业务、不改变原业务结果。仅开始原件表示未确认，不能据此说仍在执行。页面“原件已核验”表示读取时核验了保存的原件，不能补证原写入进程的未知退出。记录器时间是采样时间，不是提交、浏览器接收或下载完成时间。

## 阅读与故障处理

读取先核验完整有界目录，再显示最近20条；最多1000次操作，超限、损坏或并发变化时列表未确认，不返回假空历史。保留原件，检查配置；需要新目录时重新显式初始化和配置，不删除旧文件来重试，也不自动迁移或补登记。

备份保留原 `toc_only`／保留策略结论，恢复保留原核验等级。导出记录只证明服务端准备了指定字节，不证明浏览器接收或磁盘保存。记录不保存口令、DSN、Cookie、完整配置或报告正文；摘要不是签名，也不能抵抗同一用户整体重写文件。

## Worker 控制记录

同一记录环境覆盖`laicai.worker_control prepare --research-only|--full`和`stop --control-directory 原目录`，保留原CLI输出、退出码及等待上界。`ready`是读取，不产生记录。

prepare只准备控制票据；stop记录原控制入口已返回的停止完成结果，重复stop也可能只是复核同一原完成。记录器不重读私有控制文件，不发第二次STOP，不公开路径、nonce、PID或私有文件及传递哈希。公开对象是原launch ID，详情仅模式或两个严格整数退出0；没有前后版本和来源文件引用。页面时间是观察与登记时间，不是补造实际停止时间。

登记关闭时没有新增来源读取；登记失败不反转控制结果，不重试业务。NativeProcess关闭与完成发布顺序已[另行修复](acceptance-native-process-close-20261027.md)；本记录依旧只观察原返回，不逐调用展示内部关闭证明。正常两代研究Worker／原完成重放和四宽验收见[独立记录](acceptance-worker-control-journal-20261027.md)。
