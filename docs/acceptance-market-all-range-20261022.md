# 当前快照全部区间验收

## 实现与范围

按[三方案比较](market-all-range-plan-20261022.md)补齐两个真实入口的“全部已接入”：股票选当前已返回的完整日线rows，ETF沿原bars GET显式接受`interval=all`。默认仍三个月，保留原四区间；不增加端点、DTO版本、依赖、迁移或来源，不跨快照拼接，也不把一年／演示all称作全部。

all只跳过月份截断，均线仍在完整SnapshotBar顺序上计算后切片；首段不足保持null，研究关闭仍隐藏策略和全部MA。主报价、OHLC及来源时点不随范围改变。父区间身份变化复位局部窗口，Activity保原窗口；真实重挂／刷新保存all偏好，但不保存局部索引或旧行情。

手机五个范围按钮用三列两行，all跨两列；两个入口均保44px触控和302／255px画布。成功all结果在图下说明原快照首末日、总条数及“非上市以来全历史”；失败或撤权不显示旧all覆盖证明。ETF桌面范围按钮也定向保持44px，不改全局segmented或另增详情页。

## 单元与构建

前端首红15项中13失败／2通过；原getter的cast透传不等于真实all支持，未当产品绿。补三项边界后新18全绿，定向295与全量重叠。最终[完整前端XML](../artifacts/market-all-range-frontend-final-20261022.xml)原58136 exit0：6400通过／12条件跳过，181文件／6412节点；SHA-256 `d6ab1b8e687ce1b827caf6b238da62c6974d0c9431cda22da353895ad178bfea`。控制台242.83秒与XML根249.4961251秒分开记。旧6394节点除stock偏好原all-as-invalid改真正unknown的一个参数名外全部保留，断言／期限不变；恰增18，12项skip集合相同。

后端新36红19失败／17通过，包含真实空锚落latest的200≠409反例；修复后36通过，原API／目录／身份／pipeline定向共215通过、9项integration未选中，不相加。显式空／空白context现在按原坏锚拒绝，只有None保默认最新；不放宽非法区间或股票ETF历史门禁。随后错误缓存头4项及响应封存3项取得真实7红，修复后定向230通过／10个integration未选中，PG文件默认11通过／1资源跳过。16897和16905两次完整通过保留为修复前候选，不重标最终。

最终完整后端原84658自然终态exit0：[XML](../artifacts/market-all-range-backend-full-final3-20261022.xml)16912通过、零失败／错误／跳过，1414项integration未选中不计通过；控制台313.44秒／XML suite313.166秒，SHA `20e050ece5610be4db9c879641e4c14416c1fb483e13a7d83a36791079ce2fce`。原两条依赖弃用警告保留。命令为`backend/.venv/Scripts/python.exe -m pytest backend/tests -m 'not integration' -q --tb=short --junitxml=artifacts/market-all-range-backend-full-final3-20261022.xml`；生产三Python文件及四修改／新增测试文件Ruff／格式通过，原期限不变。

独立节点复核：16905候选→16912恰增四错误头及三封存回归，无旧节点删除；原formal CLI16860→16912净增52＝all40（含四错误头）＋PG纯11（含三封存）＋fresh1。一个Alembic假导入参数改名及四个原有运行时UUID参数按精确模式归一后，原16860多重集全保。实际PG integration1不在16912内，不用纯测试或deselected替代实际运行。

构建原12087 exit0，2533模块／10dist。主JS`index-t9sbpoKX.js`／`a2e3d7cc773780c8cb714490f2cc8836ba20881cd4579340128ededbd26e7c79`，CSS`index-DsB1ZhHe.css`／`b44e38a164210922d40251d75a612fa194dbfd4c37756a97941a855f3c37a775`，图表`PriceChart-CKcbQw7F.js`／`e82c25bb51bed8ad07c67317b4bfe47400caf9de6706d578c4b4ec30260d333e`。大包警告保留，不计性能。最终ESLint原33746 exit0；生产TSC／格式及新浏览器严格TSC／lint／格式均通过。

## 实际构建浏览器

[新8项回执](../artifacts/market-all-range-all-final-20261022T150614Z-1831e28d9948472ab37f9cdbed7c0d43/run-receipt.json)原38115 exit0：JSON／JUnit均8通过，零skip／retry／flaky／错误，27.206740秒；直接Node45704原poll／wait0，Job后代0，无强制终止。ETF／股票×1440×900、1024×768、390×844及工程305×844；305不冒充真实320设备。

ETF显式合成320条，3月67／1年262／all320，最早2025-07-30；股票遵原2026合同207条，3月67／1年与all均207，最早2026-01-05。二者截至2026-10-20。相同集合也必须按父range身份复位，不用样本数碰巧相等省略all。ETF首次1年及all各一正常GET，缓存切回可零读取；股票所有区间与局部操作均无新GET，两种口径不混。

八例local额外GET0，真实wheel使页面移动160px、窗口不变；四窄例有trusted触控。Activity保同DOM／窗口，真实卸载重挂与native document reload改变文档身份，保all而局部回320／207；最终再放大192／125。五个父按钮和局部控件分别真实定位测几何／文字／命中，不假称所有按钮及画布始终同屏。

8proof的312计划与实收响应逐条闭合，成功正文实际计算摘要，非成功只保存实收头／状态；112次实际资产下载与固定dist匹配，16原PNG摘要／大小／尺寸逐一核对。闭合合成DTO通过生产getter准入，Date固定而计时／滚动／触控真实；未保存原DTO正文，不称原字节独立重放、正常监听API或来源联验。

新16张原图已按桌面／平板和手机／工程305分工逐张查看，无新增遮挡、横溢或日期／按钮裁切。root另实际查看原窗口桌面、核心桌面、ETF手机默认摘要、市场股票手机返回各1张，共20张唯一新／代表图；重复查看不加计。镜头是定位后的阅读区：部分父按钮、画布顶部、主报价或股票成交额在屏外，不从文件名推定首屏／完整金额同屏。

## 原交互回归

原62818整体exit0，原spec／config／期限／断言未改。新8＋原90共98执行项，逐节点JSON／JUnit单次通过、零retry／skip／flaky／错误；各原poll／wait0、Job后代0，无强制终止。

| 原回归 | 项数 | 直接PID | 原回执 |
| --- | ---: | ---: | --- |
| 局部窗口四宽 | 8 | 40640 | [receipt](../artifacts/market-all-range-window-final-20261022T150754Z-5e9633c29ff24060819dce6250356d9c/run-receipt.json) |
| 股票核心五宽 | 10 | 20260 | [receipt](../artifacts/market-all-range-core-final-20261022T150818Z-32f6721ca2e94d12a22bee055f93b41c/run-receipt.json) |
| ETF完整资料／长公告四宽 | 16 | 42700 | [receipt](../artifacts/market-all-range-fund-layout-final-20261022T150843Z-81c36bddf8784e88935d7bfc9d6c9732/run-receipt.json) |
| 市场Activity／导航／阅读恢复四宽 | 56 | 33416 | [receipt](../artifacts/market-all-range-market-final-20261022T150919Z-308f50f8057b40439c3870ae188129fb/run-receipt.json) |

独立核93proof、190原PNG，其中180有原协议SHA绑定，核心10没有该字段；另96附件为市场原图副本，不重复计数。新all／原window／ETF版式共776实收响应＝708个200正文摘要＋68非成功仅头，与计划闭合；核心55／市场1452条是calls，不升级为实收正文。四类共1020实际下载摘要／字节数与10dist匹配；未逐张目视190图。

五套867源及10dist在运行前后和跨套相同。随后有两份后端源变化：迁移CLI `3cca7a85…84a157`→`4a937bc8…524045`，行情routes `be76f893…071f`→`5e4ff4b3…f133`；后者仅给history_error的三分支增加no-store。最终独立重算其余865份及10dist相同。98项没有执行迁移或正常后端错误处理，不能冒充覆盖这两项修复；前端和构建未变，原运行证据保留原源版本，新后端另由下列实际PG验收。

## 迁移准备失败与修复

首次[准备失败](../artifacts/market-all-range-pg-final-20261022T150748Z-4c9b217a80d446fb99aabae7feb45cb9/run-receipt.json)未封存库身份、零HTTP，不能反推具体原因。随后只增加闭合helper错误码／SQLSTATE诊断的[第二次失败](../artifacts/market-all-range-pg-final-20261022T151404Z-2110578eef03410981e5bf28c7a916fd/run-receipt.json)明确`PROCESS_DATABASE_MIGRATION_FAILED`，不是行情all产品红。两原进程自然exit1、Job后代0，无强制终止。

维护库只读probe确认角色／建库权限正常、UTF8无BOM，两次观察自有TEST命名数据库数为0；未连接日常业务库，不归因为口令或数据库损坏。新解释器实测Alembic父包无command属性，独立`alembic.command`子模块的upgrade可调用，定位到此前CLI延迟导入映射，而非业务迁移或执行策略。正式映射改为导入子模块，不绕过CLI调用library凑成功。

新增fresh回归实际导入五项运行依赖、不配置应用／连接DB；在固定OS／解释器PATH及审计guard的宿主中，恢复旧映射取得`import_command/ATTRIBUTE_ERROR`目标红，再恢复修复取得76通过的兼容组合＝新fresh1＋原迁移36＋formal entry9＋safe logging30。之前新宿主准备失败保留，不单独把导入或observer错误推定为产品根因。[最终XML](../artifacts/migrate-runtime-import-final4-20261022.xml) SHA `c7c725e7c13015bef869bb75c6756990ccc1d1a7154a430ecce6e4a728aea0bd`；原迁移CLI36项只更新两处假导入目标，断言与期限不变。fresh导入通过仍不等于DDL，实际迁移由后续新库单独证明。

## 实际PG与错误响应修复

[第三次运行](../artifacts/market-all-range-pg-final-20261022T152721Z-ba50e4121918465fadb67f154a76230a/run-receipt.json)已实际完成正常迁移、两次提交及9份成功HTTP，最新401条／MA原字节离线重放成立；随后失败不能称通过。离线真实ASGI确认下一空锚409没有no-store：端点预置Response头不会自动转给新HTTPException。修复仅给history_error三分支显式no-store，保原状态／安全正文／权限，全局422原本就有no-store。测试保原要求，改为先封存有界实际响应及前后指纹再作语义断言，避免失败响应消失；未走到的后续请求不算执行。该失败direct46048原poll／wait1，poll发生在终止前，但Job记录终止请求true、最终后代0，不能说本次无强制清理。

第四次[成功原回执](../artifacts/market-all-range-pg-final-20261022T153910Z-39c9c00a5749445d9e552b7001e134b2/run-receipt.json)原72167终态exit0，direct40788 poll／wait0、Job0，无终止请求；JUnit1通过、10.86秒。新自有`laicai_test_process_d935d5ec9cba4e1fbe53418e9e0d69fb`／OID1182620／所有权marker通过，正常CLI迁移至0040、62表／91保护／13序列。测试显式430日历会话，正常历史TEST写者提交400→401条，不运行Worker、监听服务或外部来源。

20份实际TestClient GET＝12个200＋7个409＋1个422，均no-store：默认及原四区间与完整all分别核对，首次默认3m为93条；发布后旧context的all仍400条，未传view_context的all读最新401条，不是默认3m变401。空／空白／坏／不存在context拒绝，不回退最新；撤研究后当前snapshot不变、strategy_result_id及全部MA为null，旧含研究context拒绝。仅注入测试目录身份，不替换HTTP／Session／行情投影。每份实际正文／头／摘要、SQL与完整前后catalog封存，独立核170条全SELECT、20次完整前后指纹相同，原400条前缀及旧锚原字节保持；末MA5／20为498／490.5→499／491.5。读取无外部IO、写SQL或行锁，62表／保护定义／序列保持；普通Session不冒充PG READ ONLY。

TestClient正常lifespan退出、API池归还、独立engine释放、零连接后仅删除自有库，测试自身按库名／OID／会话查无残留。三条警告保留：两项原依赖弃用、record_property与xunit2兼容提醒；不是无警告或正常监听API／浏览器贯通证明。

## 资源与剩余范围

15:40:49.374302Z[独立维护库只读核验](../artifacts/market-all-range-database-final-20261022.json)按第三／第四次确封存的库名、OID1181158／1182620及会话均查零，自有随机TEST前缀库数为0；前两轮无封存身份，不能编造其OID。仅连接postgres维护库，不连接日常业务库、强制断连或清理他人目标。

15:44:36.1708317Z–15:44:39.5688399Z[独立原生资源核验](../artifacts/market-all-range-resource-final-20261022.json)确认五浏览器＋四PG直接PID均不在，4174／8046无监听；六日常PID／七位UTC启动时点／路径及5173／8000／15432 owner与本轮基线逐字段匹配。SHA `317a61ac76d03c64afe8434f4e354c6517d6f34a12203607fc8b49e8b522333f`。日常0033不升级／重载；进程身份不等于自然运行的全业务库指纹不变。

本单元不勾完整MKT-04／T19：全部历史数据许可、缺数／停牌呈现、归一化、分钟线、性能、多日和日常0033切换仍分项推进。
