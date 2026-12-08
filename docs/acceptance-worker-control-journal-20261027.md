# Worker控制CLI记录：正常链路有限验收

## 结论与范围

Worker控制票据准备、原停止完成结果观察及设置页同页阅读已有限验收。默认关闭，复用现有Host journal，不新增迁移或依赖；原控制授权、stdout、退出码、30秒停止观察、60秒扫描和无限业务drain保持。

prepare不启动Worker；stop返回可能来自既有completed复核。新记录只观察原入口返回，不重读私有控制目录，不补造实际停止时间。完整敏感覆盖、实际launch生命周期、资源约束、基本运行事件和完整P0继续待办；未切换日常服务或授予金融许可。

## 正常运行

Root `12dfcb`／session `27438`，原终端 **`6edbb8 EXIT0`**。案例`.local/test-worker-control-journal-normal-793a09f7e45949ed8a138265aa345925`，receipt为passed_candidate，SHA `1c5b4a259c8d20edd9531e31e91cbacefa10070187864ed64e0ec93760ebcbd1`，无unknown。实际14:20:41.342659Z至14:21:58.219260Z。

- [正式输入](../artifacts/worker-control-journal-normal-inputs-20261027-r1.json)由`66054d`退出0封存，SHA `e11c65bddb0c591678fcaed95680969ad8df69b5cca43d3c52249c8de04e4b4b`；父程序SHA `d0de0658427522a95b01d7c63f8da157b65158627cef474b7893a2d3186ae585`。1956源／定义、38资产、6工具实际核对，包含scripts/verify_restore.py。
- 新initdb、独占TEST数据库与marker、正常0050迁移；标准venv／site及原REPO模块路径在PG前核验。PG15435、API28068；九个来源／监测开关及认证关闭，无provider、账户或金融任务。
- 两代research-only分别正常prepare、实际受控launch、ready CLI、stop；再复核第一代相同完成。Worker阶段实测14.948559秒，保持原90秒累计上界；没有缩短生产扫描或停止等待。
- 17原命令的Popen与持有native退出均0，外层句柄BOOL分别确认。API按原协议正常停止，PG smart stop；所属会话、监听和postmaster.pid退出各自核验。新库停机保留，不采用旧库或重新启动它。
- 9份完整74表／123保护／15序列捕获同时保存六类schema原数组、全部15状态及metadata／worker表原SQL JSON字符串。原schema摘要包含sequence运行值，先重算再比较。仅两代Worker的20个闭合metadata键和worker-ID序列1／2允许变化，其余14序列及全部定义、保护和业务表保持。prepare、stop重放、API／浏览器前后无额外PG差量。

ready位于Worker并发运行期间，没有独立静止前后目录；不称ready-only零DML实测。其无SQL是源码事实，无新增journal由CLI回归和最终6条记录核对。

## 记录与页面

`worker.control.prepare/control_prepared`与`worker.control.stop/stop_verified`使用独立对象worker_control_launch／32hex。详情仅实际准备模式或两个严格整数0，before／after为空、refs为空。原四／六字段返回闭合校验后丢弃路径和全部私有控制哈希；nonce及其传递引用不进入公开DTO。辅助登记失败不反转业务，ready／help不登记，失败不从路径猜对象。

完整根为6组／13成员：2次准备、2次停止、1次原完成复核、1次API配置观察。四个fresh document的clientWidth为1440／1024／390／320；每宽显式读一次Host并展开5条控制记录，无轮询、下载、写入或Service Worker。68份实际浏览器正文、38份正常TCP资产、8PNG分别保存；实际body先保存再断言。浏览器8.621秒，原UI6秒／95＋5秒期限不改。2064个矩形、64控件原测量通过，最小142×44px、无横溢。外围行情为DEMO，不算金融或Worker状态GUI。

## 独审与回归

[完整原件交付](../artifacts/worker-control-journal-independent-audit-handoff-20261027.json)：`b7b662 EXIT0`，SHA `cb7fb10e99a64b44bc10674791fa598c55f250e2ba6d9d3b773cd5792afcf2e4`。基础独审`7bc017`／SHA `5fc6107bbdf66e1942d2558ae307aaeb9b55cea7878f0ebf22b341d2b9510ffb`，重开2233个引用；原两代私有链、A重放、PG差量、全根、原native／BOOL及源／资产／工具全部核对。补件`60ad2a`／SHA `3094ddf8281be9fc882f1e87c696793a3f993588e0a1ff527cdb8fd1ef7a950d`另核启动、API原五件／nonce绑定、runtime、lifespan及应用钟。

[浏览器原件独审](../artifacts/worker-control-journal-browser-independent-originals-r2-20261027.json)：`b3fa3d EXIT0`，SHA `f46378dfac658d6654027f2371610aab96f769dbcbff282d0f4222325a23c6eb`。[8图视觉独审](../artifacts/worker-control-journal-browser-independent-visual-r1-20261027.json)：`d16de9 EXIT0`，SHA `fae23939f1c57a57837a3db38f1ba235019033694fedf269f18d0e1aaa678281`，无阻断Host布局缺陷。四viewport原尺寸查看，四长图缩到6000px高；不逐字视觉保证缩后细字，固定header／焦点link条带保持。文本／时钟／摘要依实际body和原DOM分别核。Root另看桌面及320 viewport、桌面长图；后者工具缩至463×2048，仅作整体观察。

[普通回归](../artifacts/worker-control-journal-regression-20261027.json) SHA `362e59130a6e320d8f9edf689d9016b93c5e5913fd7fd0780304fd626d5b0c82`：后端27845通过／6条件跳过／1536未选中，前端9682通过／26条件跳过；1284后端、638前端源起止一致，分别只有6／5个本模块文件变化。516针对、62独立边界、238前端专项及类型／lint／格式通过；76条保存旧记录重放字节／摘要不变。新独立构建SHA `c1d0bc4b800ab1de3f2a93ad3fe53a7d4d173fb3462b7cf14bc16f286667dc3b`，日常dist未覆盖。

## 保留反例与限制

| 原尝试 | 保留与修正 |
| --- | --- |
| delta定义`7692c6`，3失败／1通过 | False==0及额外logical字段反例；原980bd8全文／XML保留，补严格count／hash闭合准入，42项通过 |
| 外层native顺序`fce3a3`，2失败／2通过 | 原b2b父与XML保留；仅两处改为open→登记关闭→保存观察→身份guard，68项有限检查及独立AST核对通过 |
| 独立CLI测试首34通过／1失败 | 自有ready fake的参数错误，原XML／前像保留，仅修测试setup |
| 首浏览器审查器`0aa5e8 EXIT1` | 局部clock循环遮蔽result变量；真实双project seam复现后，仅两个局部Name改名为r2，16项检查及同一停机case独审通过。原审查器／日志不重标，不是正常case失败 |

本轮旧源中的NativeProcess.close未检查CloseHandle BOOL，完成文件也早于上下文退出发布；本轮外层句柄确认不能补证内部关闭。后续[关闭修复](acceptance-native-process-close-20261027.md)独立验收，不追认本轮。其余72表只保存完整指纹，没有原行文本可独立重算；未读活跃AppData控制源、密码或PG数据。父stderr仅工具回显且部分裁剪，未另存全流；业务子进程和浏览器原日志各自保存。此链不证明活跃任务排空、完整队列、自然到期、多日或完整T18／T19。

六份交付文档原字节见`artifacts/worker-control-journal-documentation-preimages-20261027/manifest.json`，SHA `694c5df0e2effd7c0f522f72f015af0475cdc56e26e1640d657d396b2fc81aca`。README及本模块plan是运行封存成员中的事后文档变化；最终handoff另核其余1954源、资产、工具与原失败结果保持。
