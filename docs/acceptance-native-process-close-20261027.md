# 本机进程句柄关闭与停止完成：有限验收

## 当前结论

NativeProcess现在检查实际CloseHandle BOOL：返回非零后才清handle并确认关闭；失败保留原归属、不重复关闭，也不再对未知或已关闭句柄执行exit_code／wait／enter。构造和双上下文保留首个异常对象，包括KeyboardInterrupt／SystemExit；辅助关闭失败不能覆盖原异常。

API与Worker首次stop在两个原句柄上下文正常结束后，才核原索引、写completed、再核索引并移除。关闭期间替换索引时不发布完成；写件期间替换时保留已写原件、拒绝删除替换目标或返回成功。已有completed分支原AST保持，不补写或追认为新的BOOL证明。这不是任意同用户竞态下的原子compare-delete。

无新迁移、依赖、协议版本、金融逻辑或权限变更；原停止授权、30秒观察、60秒扫描和无限业务drain保持。前端638源实际不变，本轮没有新UI／浏览器或前端全量结论；日常服务未切换。

## 实现与离线检查

仅改两份生产文件：local_control.py中的NativeProcess／API stop，及worker_control.py中的stop。最终SHA分别为`ccfa04e65f33f486c7d16e14b88c9d53e9d80ffed4277c53862c19c082c5824a`和`b07115baf73fe911604f3c8b5f5e288e502fbeec7b01920f57bad8cdd93ea124`。原停止业务主体与历史completed分支保持，API／Worker仅调整完成发布及增加写前原索引核验。

[API／关闭修复](../artifacts/native-process-close-api-repair-20261027.json)保存54失败／1通过原红、一次被secondary中断提前结束的首跑和修后253项针对回归；新启动测试曾复用已bound AccessRuntime，修正自有测试setup后通过，原失败不改标。[Worker修复](../artifacts/worker-control-native-close-order-implementation-20261027.json)保存原10失败／5通过，修后20新＋27原Worker＋18原CLI共65通过。独立旧源码14红／新源码17绿见[原语独审](../artifacts/native-process-close-independent-peer-20261027.json)。这些使用实际方法与fake kernel／临时票据，不称真实Windows故障注入。

[完整非集成后端](../artifacts/native-process-close-backend-full-20261027.json)：Root`6ce1c7`／session32978→`a64494 EXIT0`，27921通过／6条件跳过／1536未选中；1287源起止一致，只有2生产文件及3新测试变化，SHA `f478c67e077a1eeab21d411eae27399f7305fe16e526f2b6c78224c1e5c24242`。Ruff、格式、AST和diff检查通过；[前端638源不变](../artifacts/native-process-close-frontend-unchanged-20261027.json)另存，未重复测试冒称新UI验收。

## R2正常运行

Root`99208a`／session15198→**`6f39e1 EXIT0`**；外层dispatcher保存原子进程退出0及完整binary stdout／stderr，[dispatch receipt](../artifacts/native-process-close-normal-run-20261027-r2.json) SHA `92c0cb10fb548556e79c93087ff50d102b48bb4c3dd5338fde65fd930e9b61fc`。该dispatcher没有独立native-handle见证，不把两种退出证据混同。

新案例`.local/test-native-process-close-normal-2e0720cdbabf4662a46893a06bdebdc0`，15:43:27.009623Z至15:44:21.161665Z；receipt为passed_candidate，SHA `79b68efbfc8a50911fbcb06c7252d42ebdb9ac81d3458b9b2023e5ba0b24c848`，无unknown。正式[R2输入](../artifacts/native-process-close-normal-inputs-20261027-r2.json) SHA `1c4b4afebabd5846b1463b5fa411044536e15d76a5ad5eb8f5564fcbc277d98c`，父SHA `5afafdfb6f9cbe5604794588c449b77add7b6ef6c08fba6997685967e4038deb`。

- 新initdb／独占TEST0050数据库，六字段身份与实际data_directory固定，PG15436／API28069。标准venv／site／模块路径核验；九个来源与监测开关、认证、Host journal均关闭。
- 两代research-only原prepare／launch／ready／stop，再复核A原completed；API原启动、runtime与ready TCP、正常stop及原completed重放。Worker累计实测11.31829秒，原90秒累计上界不变。
- 17原命令Popen与持有native退出均严格整数0。10份完整74表／123保护／15序列捕获保留六类schema原数组、两表原SQL JSON字符串与全部15状态；重算schema／row摘要后，只允许两代Worker的20个闭合metadata键及worker-ID序列1／2变化。其它14序列、全部定义、保护及业务表保持；静止prepare、重放和API阶段逐点一致。
- runtime475B精确no-store，ready134B按原公开合同返回alive／数据库ready及关闭的采集／模拟状态；ready原接口没有Cache-Control承诺。两实际body及header先保存后断言，无新缓存义务或生产header修补。
- API／PG正常停止，所有所属会话与监听退出，postmaster.pid不存在；新库停机保留，没有采用或改动旧库。

父NativeDriver对17个命令holder及3个service anchor直接构造当前Base；只给该实例kernel安装转发器，调用真实原CloseHandle后记录并原样返回。20份观察均单次raw int1、非零、attempted／cleanup确认及handle清空；没有旧subclass close override。源码和失败矩阵分别覆盖观察写入失败、构造前置失败及未知后不重试。

这些是父所持NativeProcess的after-call原件。业务CLI、control.ready和ACL辅助函数的内部临时HANDLE没有被该转发器逐调用截获；其返回与完成发布依据冻结源码／原正常返回核验。标准库Popen或dispatcher的其它HANDLE也不因此获得逐调用证明。

## 独立原件核对

[完整独审交付](../artifacts/native-process-close-normal-independent-handoff-r2-20261027.json)：`34e78b EXIT0`，SHA `e1185beddb0623eabe250f5e16c2f1e21d9f64b9209ea12200f9da1d7ef95363`。基础`096580 EXIT0`重开2082引用，实际1948源／5工具无变化；17原命令、10PG捕获、六身份、两代控制五件及A／API重放、正常API链和两HTTP均核。补件另核原应用钟、实际CLI stdout重放逐字相同和ready完整DTO。其余72表只有完整指纹，没有原行文本可独立重算。

[Driver／完整流独审](../artifacts/native-process-close-driver-originals-r2-20261027.json)：`94b739 EXIT0`，SHA `708b02096686e4c38601c7e7bf48a0662302f32725f3c5a3c5b3f6c562a0e721`。20个原观察、17对完整binary流和原退出均核；父stdout137B／stderr8772B与原dispatch哈希匹配，child0及外部Root0分别绑定。36个纯gate、Ruff和精确pins通过；没有新浏览器或服务操作。

## R1未知与另次收尾

首轮`228856`／session86478→`106422 EXIT1`，原子程序退出1。案例`4072abe7655b48679f40cc198a310c46`的unknown SHA `7b991c254eb1fb1045adc9c02b52d93a26c270badece08fc2e1c1fc18f9bca9e`保持：14命令中12对0，API／PG原Popen exit_code仍为null，native_exit_code键未记录。

失败是验收capture误将ready200也强制要求no-store；实际runtime与ready正文均先保存。原源码／输入／wrapper流、真实响应反例及原失败XML保留；只修artifact的固定URL及runtime专属header检查，独立26项通过。生产main／health、预算及Core修复未改，R2另用全新库。

Root后来执行独立正常停止`cf9b39 EXIT0`：原票据API stop、PG smart两条新命令双0，重新持有的三个原PID／100ns birth／image／parent身份及新Base BOOL另核，六身份、会话／监听与data_directory按原脚本确认。独立stop receipt SHA `9884ff9c81232dcf88a75654c42ff65e462b9acab2e5f5e52457cf1354bb5df4`不补写原未知退出，也不把原1重标0。[R1保留独审](../artifacts/native-process-close-r1-independent-retention-20261027.json)与[Driver unknown独审](../artifacts/native-process-close-driver-originals-r1-unknown-20261027.json)分别保持原范围。

## 交付边界

此链不证明活跃任务drain、完整队列、计算CPU／内存限制、多日、真实金融任务或完整T18／T19／P0。所有源、预算和实际测试范围按本模块单列，不以旧浏览器或后来的正常停止替代原未知。

八份文档原字节保存在`artifacts/native-process-close-documentation-preimages-20261027/manifest.json`，SHA `130434a5600fc5eb000ef9efe47ecced3f9c64c839ec96f8140e1a67b3a14ba3`；只有README属于运行source成员中的事后文档变化，最终handoff另核其余1947源／5工具和全部原结果。
