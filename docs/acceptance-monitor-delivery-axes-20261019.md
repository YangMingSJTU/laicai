# 当前 API 监测双轴工程验收

## 结论

2026-10-19完成来源事件投递与其他来源采样的独立表达。此前“有积压”会被降为来源不可用，页面因而误称读取失败；当前两项结论常显，同页展开依据，不改变任务数字、旧事件或金融记录。

这是有限工程验收，不是服务已启动或持续运行证明。迁移头仍为0031，无新依赖、金融冻结源码变更或日常/保留库升级；没有启动监听API、Worker或无限监测循环。

## 方案与合同

比较仅改文案与拆分合同，选择后者：稍增校验和测试，但能准确表达故障、积压同时发生及范围隔离。

- 只接受`platform-incident-publication/v2`和`platform-incident-monitor/v2`，不兼容回退v1。
- 每次确认保留本scope的`source_outcome=sampled|unavailable`与`delivery_outcome=no_pending|pending`。采样成功、有积压为`delivery_pending`；两者均异常时主态为`source_unavailable`，但两项均保留。
- 后续publisher在自己的RR快照反连接未回执来源：Run取`after.data_mode`，Attempt取`context.data_mode`。前一消费批的全局`has_more`不污染另一scope，不公开跨scope计数。未知范围失败关闭。
- `no_pending`只表示该快照可见的已提交集合无待收取，不包括未提交或快照外提交，也不证明完整历史、业务健康或持续追平。
- busy/failed/超期/停止中不借旧提交作本轮成功。busy不能反证同次调用此前的消费事务没有提交；failed也不证明回滚。重启、TTL、撤回与取消排空保护保留。

## 实际验证

| 验证 | 结果 | 证据 |
| --- | --- | --- |
| 后端全部非integration | 7,420通过；1,224明确排除，68.82秒 | [JUnit](../artifacts/monitor-delivery-axes-backend-20261019.xml) |
| 后端聚焦合同/状态/API | 228通过，已包含于上述全量 | [JUnit](../artifacts/monitor-delivery-axes-focused-20261019.xml) |
| 新自有PostgreSQL | 3新双轴＋8投递＋4捕获通过，78.80秒 | [JUnit](../artifacts/monitor-delivery-axes-owned-pg-20261019.xml) |
| 前端全部 | 83文件、3,183通过，32.64秒 | [JUnit](../artifacts/monitor-delivery-axes-frontend-final-20261019.xml) |
| 离线浏览器 | 13新双轴＋8来源历史回归通过 | [双轴](../artifacts/monitor-v2-offline-final-20261019.xml)、[回归](../artifacts/monitor-v2-task-transition-regression-20261019.xml) |

PG仅使用双隔离开关、私有逻辑admin目标和经过所有权核验的新随机TEST库；正常写者生成101边，首批100后只剩Attempt，实证context分类及fixture积压不污染real。另覆盖消费后新Run提交、真实来源读取失败、两者并存和下一轮恢复。反向real积压由纯查询投影测试覆盖，不伪造real研究来源。

真实ASGI路由在进程内读取runtime；SQL守卫核对身份RR/只读、不读取来源/回执/异常表，GET前后全库指纹一致。没有main lifespan、监听服务或Worker。所有临时库均按精确名称/OID/owner/marker正常清理，未强制终止连接，原库不在测试目标中。

前端严格拒绝数组/对象式枚举，修复`String(...)`强转把`["pending"]`接受后误显“无待收取”的问题。浏览器实际验证该坏200、v1、HTML403、空404、503均撤下双轴，不改任务或固定历史；另验旧提交、API重启及过期。

Ruff检查及466个Python文件格式检查、ESLint、Prettier和生产构建通过。入口包870.88kB、gzip247.36kB，仍有超过500kB警告；本次不声称包体或性能达标。两项框架弃用警告保留。初始4个查询单测仅因误期待SQL为`"after"`带引号而失败，修为实际标识并增加精确绑定参数断言后通过，不放宽查询行为。

## 页面检查

1440×900、1024×768、390×844各生成积压、双问题、展开依据三图。root实际查看4图、独立复审查看其余5图及三宽旧摘要，未见横向溢出、遮挡或长标识裁切；手机说明较密但正常换行。截图明确标记演示/TEST，不冒充在线API。

- 桌面：[积压](assets/monitor-delivery-axes-20261019-1440-pending.png)、[双问题](assets/monitor-delivery-axes-20261019-1440-both.png)、[展开](assets/monitor-delivery-axes-20261019-1440-details.png)。
- 中屏：[积压](assets/monitor-delivery-axes-20261019-1024-pending.png)、[双问题](assets/monitor-delivery-axes-20261019-1024-both.png)、[展开](assets/monitor-delivery-axes-20261019-1024-details.png)。
- 手机：[积压](assets/monitor-delivery-axes-20261019-390-pending.png)、[双问题](assets/monitor-delivery-axes-20261019-390-both.png)、[展开](assets/monitor-delivery-axes-20261019-390-details.png)。

完整确认/金融来源生命周期、安全记录、市场注册策略切换、真实个股资料、持续后台及完整PRD仍待验。此单元不勾选T19总项。8037原0028源库未切换；无须为自用产品维护历史兼容，升级前一次快照用于数据回退，不是长期双版本方案。
