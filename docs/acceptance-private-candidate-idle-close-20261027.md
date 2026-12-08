# 私有候选读取器：底层关闭有限验收

## 当前结论

已修复原事务commit／reset正常，但底层DBAPI.close抛错在日志关闭时仍交付Candidate的问题。本次仅增强私有候选读取器新建、独占engine的关闭见证；原金融／权限函数、RR／READ ONLY事务和Session主体、原时钟、共享dispose_checked、PoolReadWitness及全局日志保持。

新PacketDriverCloseWitness绑定原engine、pool、同步dialect及线程，只在该dialect实例包裹原do_close／do_terminate。原方法返回后严格核原连接closed is True；原返回／异常原样传播，terminate→close按同一连接身份去重。跟踪全部已知连接与inflight，原dispose仍独立执行；完成时核old／new pool无借出、全部驱动连接已关闭，拆监听并精确恢复原实例属性。

任何异常、状态未知、身份变化、半安装、拆卸或恢复未确认均阻止Candidate返回。最初业务ReadRejected／KeyboardInterrupt／SystemExit优先。事件只证明自身发生，不能把pool.close前置事件或engine_disposed当作底层调用成功；closed为驱动状态证据，不是任意传输故障下的TCP资源／硬时限保证。

## 原红与针对性绿

[独立原反例](../artifacts/real-finance-packet-idle-close-finding-20261027.json) SHA `48441fa04906ae13154551f558b2547d3281af9dd72903573213a099e00cdb53`。原`60d07a`退出1、2失败／7通过保持：三日志模式均实际commit1、正常rollback／reset1；close事件先发生，实际DBAPI.close随后抛错，engine_disposed仍发生。正常日志拒绝，logger.disabled和全局logging.disable两模式错误放行。

[修复收据](../artifacts/real-finance-packet-idle-close-repair-20261027.json) SHA `d53d05668cb863463a3296048502a9d105c927fc49a3680dd67f71bee3c41c3d`：`99ad65`退出0，137项针对检查、Ruff通过；`f74a08`核原六个金融／权限函数、完整事务体及全部旧read／reset测试assert AST不变。前像manifest SHA `bd445db9e13780383f2bb001a37dc396d30b434af5a10d608e0a9467ae4b8e25`。

矩阵执行真实SQLAlchemy Engine／QueuePool及原读取器，只有公共engine／Session构造使用闭合内存输入；原_fixed_packet、来源许可、合同和实际pool／日志行为不mock。新增closed属性与pool dialect绑定对齐正常create_engine的所有权关系。纯测试禁止socket、Popen及psycopg.connect，不注册合成real DTO、不写资料包文件。

[独立复核](../artifacts/real-finance-packet-idle-close-independent-review-20261027.json) SHA `211de2c9c20f73e4aa93cfedb1eda14e9fc35c2cfa43105a1f3afd312e67acdf`：`4ef6a1`退出0，142通过，包含137及原5个集成负例；`25f05c`另核最终六文件、前像、AST及原红字节。实际同步PGDialect_psycopg的嵌套terminate、调用返回／原异常、strict closed、old／new pool借出、半安装／拆恢复及primary均核。finish后实际在recreated pool重新checkout／dispose，旧见证的known／replacements不再变化，实例方法已恢复；不只检查旧target的event.contains。

## 最终全量与源码

Root `7f0d82`／session `80233`，原终端 **`aa17ce`退出0**。[普通后端全量](../artifacts/real-finance-packet-idle-close-backend-full-20261027.json) SHA `9f228390702ba0cb30728ac67a5b7f87b3c0a40bba842575fb47127a12f08d69`：27626通过／6条件跳过／1536未选中，399.94秒；1276源成员起止封存一致，原单项期限未增加。

相对上一个reset全量，精确六文件变化：

| 文件 | 最终SHA256 |
| --- | --- |
| execution/real_finance_packet_read.py | 5c5b55554ac1b5ef4380a52f7d2450c7b0ddddb67427b139e0c0d193f7796edc |
| platform/packet_driver_close.py | 3b81a03d9fdc5dbff6ad2eea30667a0c329bea3757d9115e1b601cefb9aecaf1 |
| tests/test_real_finance_packet_read.py | f438f956fabb9e802012ee43e4c412dbf75e6a4ce17bfbfa1231c9b2892b2854 |
| tests/test_real_finance_packet_pool_read.py | 51bea4216c3360ad581c69854671c39b3a875f7df96a9e323d433eafb0f80999 |
| tests/test_real_finance_packet_idle_close.py | 601abedf0dfb2596c30bd9847ae972e71d187f0bab6d790f9845f5e267dc6cda |
| tests/test_packet_driver_close.py | de4f732a52ad37b21a1f98aeca0bae55db92fed808af8da5334b4d750958442a |

前端638输入及38既有构建资产保持，没有新增前端测试或浏览器、迁移、依赖、金融事实、冻结manifest或日常切换。原两个故障矩阵、上一个reset全量／handoff及计划日志正常服务原件保持原时点；新的通过不重标旧红。

本切片没有真实PG、来源、CLI文件生成、journal桥、API／UI或多日证明，也不声称修复共享dispose_checked的所有消费者。后续使用当前代码的新封存实例，保产品备份的精确code gate，不改旧金融观察或拿旧实例当新实例。

## 后续与交付

下一步在原reader和三文件writer确认返回之后接本机记录，维持candidate_only、原CLI两字段stdout、失败码和用途限制；登记失败不重做导出或撤销文件。正常正例另从可核验原TEST资料建立新私有副本，复制前重核cold、身份和完整性，原库保留；副本不称产品restore或新system ID集群。

文档前像manifest为`artifacts/private-candidate-idle-close-doc-preimages-20261027/manifest.json`，SHA `5cc5e0cf4df2bab782591b6687cf22b2c16a14ed647d990adec8198f86c639d9`。[交付核对](../artifacts/private-candidate-idle-close-handoff-20261027.json)另封存本次最终源、文档、前端未变和原故障结果保持。
