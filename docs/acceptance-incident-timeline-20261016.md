# 同页异常事件历史与缓存撤回验收

日期：2026-10-16。结论：固定事件前缀的同页时间线及权限撤回缓存修复通过工程验收；不等同完整来源历史、金融正向恢复或日常持续上线。沿用0029，不新增迁移或改变已存事件哈希。

## 实现与取舍

比较一次加载全部事件和独立固定水位分页，选择后者：首屏/输出有界，旧事件按需同页展开；代价是多一层游标及完整前缀核验。每次最多20个，从所选主记录head/watermark按ordinal向前看；不是新页面或抽屉。长链每页仍线性验证全部前缀，不宣称查询成本恒定。

- 新只读入口`GET /api/v1/system/incidents/{incident_id}/events`。原事件头与水位必填；首读取新服务端检查时点，后页固定该时点、库身份、scope、head、水位及总数。新头不混入旧页，冲突409要求刷新上层后重新核对。
- 先完整核验链再切页，一次线性生成每个事件的当时记录。全局sequence可有别的流造成间隔，流内ordinal连续；不把合法等时高版本当乱序。
- 知悉事件精确复制原状态、快照、来源与检测时点，只有记录时间更新；未再报告保留原来源快照且为unverified。历史事件没有确认/重试/补做按钮，旧知悉不作用新头。
- UI默认折叠、懒读取；三种宽度显示年份、平台记录/观测时点、事件类型及当时依据。原当前提醒/数量不受时间线影响。
- 403、404及坏200会同步撤下相应scope的摘要/列表或异常历史/时间线缓存，通知活动observer、取消旧GET，不取消POST。普通未撤权503/网络失败可保留明确标记的旧快照；撤回后只有新核验200才能恢复。
- 已取消旧GET的迟到403不能撤下新核验结果。未知ACK结果仍用原UUID/原事件头重试，未改写入语义。

## 实际验证

| 检查 | 结果与证据 |
| --- | --- |
| 相关后端/API及原九类/11扫描/恢复保护 | [2,396通过](../artifacts/incident-timeline-backend-final-20261016.xml)，7.92秒、0跳过；含新增66分页/DTO、33 ASGI、35存储及53恢复保护测试，不是全后端总数。 |
| 全量前端 | [2,184通过 / 59文件](../artifacts/incident-timeline-frontend-final-20261016.xml)，25.99秒、0跳过。 |
| 当前代码真实PG/HTTP | [4通过](../artifacts/incident-timeline-postgres-final-20261016.xml)，12.69秒、0跳过；原3基础/扫描案例与新增时间线1项。 |
| 非空备份副本升级 | [另1通过](../artifacts/incidents-upgrade-restore-pg-20261016.xml)，原44个业务/队列表及四金融导出保持，详见[恢复记录](acceptance-incident-upgrade-20261016.md)。 |
| 专用时间线浏览器 | [9通过](../artifacts/incident-timeline-browser-20261016.xml)，13.44秒；严格GET模拟，无业务写入。 |
| 最终组合浏览器回归 | [69通过](../artifacts/timeline-final-browser-20261016.xml)，100.55秒、0跳过；原50、知悉10、时间线9全部重跑。 |

新增PG时间线案例只在自有随机0029库保存受控Finding：同一流23个等时事件，含真实平台ACK/not_reported；20+3分页、两scope/shared、跨scope404及实际库不匹配403。连接呈现为上海时区，公开时间严格UTC；GET全SELECT/RR只读，无行锁或业务来源读取，库指纹保持。新事件追加后原cursor尾页逐字节相同；重新首读仍是旧前缀，但检查时点可更新，不夸称整个新首屏字节恒同。

四项PG各使用新自有库，核实名/OID/owner/COMMENT后仅清理自己的库；来源0028指纹始终不变。另一个备份恢复副本也仅清理本次自建库，源与临时备份可重建。没有API/Worker进程、真实金融派发、provider、日常升级或服务切换。

## 缺陷回归证据

同日独立审查发现旧缓存会在权限撤回后503/收起重开时复活。保留真实默认缓存的红测，而非用`gcTime=0`掩盖问题：

- 异常主列表[6项红测](../artifacts/incident-parent-privacy-red-20261016.xml)均复现；修复后的6项绿测及跨已缓存筛选、有效200恢复、迟到请求在最终全量中通过。
- 原任务摘要/列表[9失败/1通过](../artifacts/system-alerts-cache-withdrawal-red-20261016.xml)；修复后[78项通过](../artifacts/system-alerts-cache-withdrawal-green-20261016.xml)，包含12项新增安全/正常旧快照回归。
- 已取消时间线GET迟到403的委托撤回[1失败/1通过](../artifacts/incident-aborted-read-red-20261016.xml)；补signal guard后，相关[190项最终通过](../artifacts/incident-timeline-unit-20261016.xml)。

没有把多条红例当多种产品缺陷；原接口隔离边界未放宽。StrictMode双首GET和404静态文案的浏览器测试定位调整另作harness修正，不冒充产品故障。两个原第三方弃用警告保留，依赖锁未改。

## 页面与构建

以下六张实际视口图由root与实现者逐张检查，时间层级清晰、长引用可换行，无横向溢出或主要控件遮挡。手机下沿裁切可正常下滚，不是拼贴或全部事件同时可见。

| 视口 | 历史摘要 | 当时依据 |
| --- | --- | --- |
| 1440 | [截图](assets/timeline-1440-summary.png) | [截图](assets/timeline-1440-details.png) |
| 1024 | [截图](assets/timeline-1024-summary.png) | [截图](assets/timeline-1024-details.png) |
| 390 | [截图](assets/timeline-390-summary.png) | [截图](assets/timeline-390-details.png) |

最终组合回归另生成独立`timeline-history-*`、`timeline-regression-*`、`timeline-scans-*`截图，未覆盖前序incident/full-scans历史产物。root逐张查看[历史1440摘要](assets/timeline-history-1440-summary.png)/[明细](assets/timeline-history-1440-details.png)、[1024摘要](assets/timeline-history-1024-summary.png)/[明细](assets/timeline-history-1024-details.png)、[390摘要](assets/timeline-history-390-summary.png)/[明细](assets/timeline-history-390-details.png)六图；另由独立审查者实际查看10张390代表图，覆盖账户诊断、确认、决策、比较/预测、图表故障/恢复、提醒及扫描，不声称人工查看全部回归截图。浏览器业务HTTP全部模拟；只有知悉10项允许精确匹配的合成ACK，其他GET-only，所有未匹配/外网/写请求拒绝。

生产构建、ESLint/Prettier、相关32文件Ruff/格式通过。主包743.24kB（gzip212.79kB），500kB提示仍在，不是性能验收。JS`index-CyeMNRe4.js` SHA-256为`148e2559159b25010872388dd49c07c74cb0d523155f35915581feb16c2c9cb9`；CSS`index-DvMlHS96.css`为`3b2301a3be7352dabc74aaab51860b82a3ec581e6d91af1a43f9f494768ac2e8`。

## 当前运行与剩余边界

原8000/8037仍装载0028，ready200但scans/incidents404；Worker0、日历过期，实际自动更新未恢复。新代码严格要求0029，不能把旧进程ready、构建或mock当新服务已装载。没有为测试升级原源库、重启服务、切代理或规避执行拒绝。

仍需金融正常ready的明确报告/检查证据、顶部当前/历史错过分离、实际监测状态、消费者心跳、安全事件、完整来源转换与现场异常→提示→恢复/五分钟可见性。历史missed不会由新窗口成功抹除，采样记录也不等于完整历史。整个台账及T18/T19/T20仍待验，见[TODO](../TODO.md)。
