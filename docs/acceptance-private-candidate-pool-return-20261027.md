# 私有候选读取器：连接归还有限验收

## 修复与范围

已修复日志关闭时SQLAlchemy吞reset错误后仍返回Candidate的问题。仅在原读取器首checkout前挂载既有PoolReadWitness，覆盖原Session／事务／connection退出，在原dispose尝试之后完成检查并拆监听；无法确认时使用既有静态CLEANUP_UNCONFIRMED。最初ReadRejected、KeyboardInterrupt和SystemExit优先，不被后续清理覆盖。

旧日志Handler、logger类型与附拆检查、dispose_checked及原拒绝语义保留。原六个金融／权限函数、完整RR／READ ONLY事务和Session主体、全部旧测试assert AST不变。旧假engine的精确sentinel pool仅在所属fixture中使用闭合替身，其它pool委托真实类；新增测试独立执行真实Engine／QueuePool。

这是纯资源生命周期验收，没有PG、provider、Worker、正常来源候选、CLI三文件、journal桥或页面链路。底层idle DBAPI.close问题另已复现，尚未修复；本结果不能称为所有dispose路径已独立于日志。

## 原红与当前绿

[原复现](../artifacts/real-finance-packet-cleanup-muted-finding-20261027.json) SHA `bd56aac6f666d5c7b16177cddeb0fefbe9ee10c99de55961e5112f967c20fd1c`；原`f359e5`退出1、2失败／7通过保持。真实SQLAlchemy 2.0.54 Engine／QueuePool、无外部IO的DBAPI在原commit之后reset抛错；正常日志拒绝，而logger.disabled及全局logging.disable两种模式错误返回typed合成Candidate。

修复后的三种日志模式：干净归还均可返回，实际reset异常均拒绝；原commit、reset异常、DBAPI关闭和pool checkedout分别观察。只替换公共engine／Session构造输入，实际_fixed_packet、来源许可和合同校验保持原函数。socket、Popen与psycopg.connect在此矩阵禁止；合成DTO不持久化、不冒充真实来源。

[修复收据](../artifacts/real-finance-packet-pool-return-repair-20261027.json) SHA `ef340eb49275cb974c09a9c6a07c4b165d3a968aa72924262e42faa6892ab8a6`：`daa2ea`退出0，101项针对性检查、Ruff及差异检查通过；前像manifest SHA `3d9be632c37391fdf567cb3f81c63df9e3c975e5ff92e60c02ebec9f5fdd74bd`。

[独立复核](../artifacts/real-finance-packet-cleanup-independent-review-20261027.json) SHA `bef29f2fa2c313a2bdfb4475358738762967f91884bf91e047d3291897175fa3`：`97a9a2`退出0，106通过，包含原101及5个集成反例。真实pool下半挂载、finish false／raise均拒绝并拆监听；全局日志关闭、实际commit／reset同时发生时，原Session ReadRejected和KeyboardInterrupt对象保持。`2a3d5a`另核前像、当前源码及AST边界，原红所有字节保持。

## 全量回归和代码身份

Root `cfcddd`／session `18084`，原终端 **`1670f4`退出0**。[普通后端全量](../artifacts/real-finance-packet-cleanup-backend-full-20261027.json) SHA `1da63c5c97800bc3756c0614243654e96f6cd8ccde76653838b297a1c48550bc`：27590通过／6条件跳过／1536未选中，404.80秒；1273源成员起止封存一致。相对计划日志最终r3，只有以下三个源／测试文件变化：

- `execution/real_finance_packet_read.py`：`4590bcce1dd2a9623235fafd4e8cd7bcb655a314b359a8fa9e87977707b17eee`。
- `test_real_finance_packet_read.py`：`64c351a5279c556ecec884b1499ee1b655a3c5540e1bf64d53b98b3232103e82`。
- 新`test_real_finance_packet_pool_read.py`：`41e58549feac923cae615458df334835dbf9070fabbaf62bf85c408a15e152d1`。

[前端未变核对](../artifacts/private-candidate-journal-plan-frontend-unchanged-20261027-r1.json)为`3cca07`退出0，SHA `707e49911ef741a61f856f2417acd13280364f320e412dd6cc2bde9790c99d1f`；638源输入与38既有资产逐项保持。本次没有重跑前端或浏览器，不把上轮页面当作本次新增链路。

金融封存使用明确模块清单，固定MA／账户／回测相关清单不含本reader或PoolReadWitness，因此本次不要求重写原策略／观察。另一方面，正常API全backend源码身份、产品备份的backend_fingerprint及同工作区计划指纹会变化；后续正常当前代码验收须新源码封存和合法新release／backup，不能忽略旧包精确restore gate或把旧实例当当前实例。没有修改冻结manifest、金融事实或日常服务。

## 下一步及交付

候选登记前继续修复idle close的已复现漏报，独立记录新原红／绿；reset的通过不覆盖这条路径。私有资料包仍维持candidate_only，不授金融用途。旧v2保留材料已核候选193行及snapshot／日历收据对应，但当前只找到物理data和两份review，没有产品备份六件套；候选JSON不能作为正常数据库正例种子。

文档前像manifest为`artifacts/private-candidate-cleanup-doc-preimages-20261027/manifest.json`，SHA `580c22b8e7915f5591554a23b8c33f7fc68dff39d2a0542562bd78e533b195af`。计划日志的原运行／文档handoff仍保留原时点；随后技术方案前两处待办字样澄清为“自然触发”，不重标按需Task结果。本模块交付文件和原收据保持由[独立交付核对](../artifacts/private-candidate-pool-return-handoff-20261027.json)另记。
