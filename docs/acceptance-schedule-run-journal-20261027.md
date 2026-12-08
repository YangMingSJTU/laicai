# 计划实际运行记录：有限验收

## 当前结论

真实Windows Task按需执行、正常API／四宽页面、完整原件及视觉独审通过。计划运行新增本机记录，分别展示原created、not_due、rejected、unconfirmed和可空归档，不改变原退出码、daily门槛、运行时钟、锁或备份函数。默认关闭，无新依赖或迁移，仍为`0050_sensitive_access`。

新计划使用私有plan／DPAPI v2和公开status/v2，冻结登记配置三态；Task显式传递目录及`-I -B -m`，不依赖终端Python路径或记录环境。公开状态不显示路径，只说明计划冻结配置，不保证任务已运行或登记成功。旧计划不自动改写，需要明确新建。

本次没有日常服务切换、研究Worker、真实金融许可、恢复、03:00自然触发或多日证明；完整P0、T19／T20仍待验。

## 正常执行与边界

Root `744100`／session `13554`，原终端 **`b1e5d7`退出0**。新案例`.local/test-schedule-run-journal-normal-7c253d5e35b647b98fb6cbe3f6d55e14`，原receipt为passed_candidate，SHA `dbef4a33d9ce87d5560b4ca9a939ad34643268ed8e4fcd916ddfecb40be44210`，无unknown文件。实际运行09:59:52.692351Z至10:01:34.397326Z。

- [r2输入](../artifacts/schedule-run-journal-normal-inputs-20261027-r2.json) SHA `5658439248c98136c1506bc9088dec325246c53f9508097e1474f26753250107`；父执行器SHA `974f79ac818905a0dd6382bfde985943fd14731c27ebe723992d94f31bbe8ac0`。1938个源／定义成员、38个构建成员、11个工具在原运行前后核对。
- 全新随机、标记及六字段身份核验的TEST库。复制工作区使用真正pyvenv.cfg、原解释器与普通.pth；先通过prefix、sysconfig及模块归属检查，再正常迁移、初始化归档、准备并安装独立Task。没有运行旧验收脚本的whole-execute。
- Task Scheduler实际按需执行两次：首次创建归档，第二次原daily规则返回not_due。每次Run在同次COM调用内核XML原SHA；两次launcher／worker共4个独立原生句柄均自然退出0并确认Close BOOL。系统启动的Task进程没有父Popen或stdout采集，不冒称已收集。
- 原下次边界保持2026-10-28 03:00北京时间，位于900秒验收预算之外；没有调时或缩短生产间隔。正常移除本案例Task并实际查询not_found，再启动API与浏览器。归档保留，核验等级仅toc_only，没有执行恢复。
- 基线及安装、Task移除、API读取、浏览器、API停止后共6份完整目录，74表／123保护／15序列定义及全部15个序列状态一致，无审计DML。归档logical中的全部表指纹也绑定原来源。
- 18个原Trace命令包含6个COM控制器，原Popen及所持native退出均0，流原件和Close BOOL分别保存。API正常生命周期退出，PG使用smart stop；没有Kill。原API launcher／server和PG、所属连接、监听退出分别核验，数据保留。

## 页面与记录

正常28066服务认证、采集及监视关闭；页面外围报价仍是DEMO，备份状态和记录来自实际HTTP。四个新上下文和独立文档实际clientWidth为1440／1024／390／320。每宽按按钮读取一次status/v2，再显式展开读取一次本机记录；不轮询，不发送业务写入，不使用假响应或Service Worker。

实际完整根13个文件、6组记录：准备、安装、两次run、移除、API接受配置。两次run各绑定原started／result的字节摘要、源时间和结果；not_due不写成创建新归档。归档存在与保留清理未知分别建模，不能凭归档存在反推created或自动补跑。适配器不二次解密、连接PG或执行备份；run缺省关闭在配置、文件和运行上下文读取前返回。

保存72份实际浏览器正文、38份父流程TCP资产和8张新PNG；正文均先保存再断言，未用计划hash替代实际字节。实际浏览器约10.25秒，原UI6秒／浏览器95＋5秒／父900秒预算保持。1412个目标区矩形及40个控件核对无横向溢出，最小命中高度44px。两个run的状态、时间、归档与引用均同页展开。

## 独审与普通回归

[完整原件独审](../artifacts/schedule-run-journal-normal-independent-originals-r2-20261027.json)：`401063`退出0，2701个重开引用，SHA `1bfbd153dd79cfbce6f6983b12b6310893b6f53ae3bbae90bbd136e4139ccd71`。来源／副本／构建／工具、6目录及全部序列、Task原结果／移除、完整journal、6件归档及ZIP全部成员、控制链和原正常退出均核。

[浏览器原件独审](../artifacts/schedule-run-journal-browser-independent-originals-r2-20261027.json)：`44b3c2`退出0，SHA `d60cd0de3c2455767f3d7077e6d394068497170dccb9b740db99298a09ec79b6`；实际正文、资产、四文档、状态／原件绑定和runner／native退出0、空job与Close BOOL分别核。两份独审均在交付文档修改前确认全部1938源成员一致。

[视觉独审](../artifacts/schedule-run-journal-browser-independent-visual-r2-20261027.json)：`56bae5`退出0，SHA `09b9a3012867e6871d8e7966c933f8fd8b240761a67b6593855ddb857f80bed8`；8图逐张实际查看，无本轮阻断缺陷。4张viewport保持原尺寸，4张长图在original查看器缩至6000px高，只作整体流向与换行观察，不声称逐字细读。Root另看桌面状态、320状态及320长图，后者默认查看器缩至2048px高，同样仅作整体观察。

[普通回归](../artifacts/schedule-run-journal-regression-r3-20261027.json)：最终前端9607通过／26条件跳过，非集成后端27581通过／6条件跳过／1536未选中；起止638前端、1272后端源成员分别封存一致。类型、lint、格式及[独立构建](../artifacts/schedule-run-journal-build-20261027-r1.json)通过，日常静态目录未覆盖。全量第一轮6个测试边界失败保留：历史v1夹具错用当前v2常量、旧验收输入未解包新parser绑定；只修测试隔离和输入壳，原断言、历史执行器和生产合同未放宽。r2全绿早于Task增加-I/-B，最终r3另完整通过，不混为同一源范围。

未采集PG原始行文本、六份原schema组件数组、原时点端口快照和Task stdout；目录摘要不能冒充从原行独立重算，后续独审也不能补证原时点原生状态。六件归档不等于恢复通过；没有容量满1000次或多日运行证明。

## 原失败与交付

R1案例`4315ea9a…`的原终端`fdec12`退出1：实际Task已created→not_due且移除，父执行器用主仓库控制模块读取副本API，被原工作区归属校验正确拒绝。原unknown SHA `c736c8c5200e81310b78744a371581db9cbe432bbff922deb0bdf68d068079e4`保持。仅将新父执行器改为按原SHA载入副本独立模块，并核其REPO／文件身份；没有patch主模块或放宽生产校验。

随后独立正常stop为`4bf8d8`退出0；[停机原件独审](../artifacts/schedule-run-journal-r1-independent-retention-20261027.json)为`955aa3`退出0，SHA `ca3a6541b8b6fb4da91d3d47097939dc6ded5756d78470645ce1bd435cbd4004`。原API／PG Popen退出仍不可用，新持有句柄与正常停止分别确认，不重标原unknown。SQL结果行和原端口快照未单独采集，保留该限制。

交付前像为`artifacts/schedule-run-journal-final-documentation-preimages-20261027/manifest.json`，SHA `557cc5a79c2a9e41041d777ad8ce6867d9a4b3f265a25c6a197e8fffc76eb740`。交付文档修改只影响原封存成员中的README，其原前像精确匹配r2输入；[交付核对](../artifacts/schedule-run-journal-documentation-handoff-20261027.json)另封存新文档及其余源／资产／工具和旧结果保持，不把新文档当作原运行输入。

私有候选文件CLI、配置编辑、口令轮换、Worker控制、自然到期和完整敏感操作覆盖按TODO继续。
