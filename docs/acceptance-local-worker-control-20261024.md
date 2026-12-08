# 本机Worker合作停止：有限验收

日期：2026-10-24；结构：`0045_stock_cash_evidence`。本轮完成正式Windows Worker的启动、合作停止与原任务重启核验。实际范围为新拥有TEST空库、研究模式、单个真实健康任务；活跃扫描线程的数据库阻塞、完整队列及多日运行另验。

## 操作与停止语义

```powershell
pwsh -NoProfile -File scripts/start-worker.ps1
# 使用启动时第一行打印的完整原控制目录：
pwsh -NoProfile -File scripts/stop-worker.ps1 -ControlDirectory '<原控制目录>'
```

启动要求PowerShell7、项目虚拟环境和明确的 `LAICAI_DATABASE_URL`，默认仅消费 `platform`、`research`。显式 `-FullQueues` 才选择完整队列，仍受原Worker安全门禁约束，本轮没有实际验收完整队列。脚本不迁移数据库、不收养既有进程；日志分别写入 `artifacts/worker-<launch_id>.stdout.log`、`.stderr.log`，每次启动使用独立文件。

控制目录位于 `%LOCALAPPDATA%\LaicaiWorkerControl`，与API控制独立。索引绑定仓库及原配置目标指纹，同目标不同模式也不能重复启动；实际数据库的原presence独占锁继续保留。配置目标hash不是数据库OID或权限证明。停止必须显式指定原目录，不按当前环境、API端口或“最近Worker”猜选实例；实际空闲及重启停止均在当前URL被改为无服务的端口1后通过。

ready在原安全门禁、真实presence锁与实际Procrastinate consumer登记后发布。它绑定独立Worker UUID、原worker／venv launcher的PID、FILETIME出生时钟与镜像、presence原会话及consumer ID；两次启动ready分别重验当前源码、结构和配置目标。随机能力只在私有文件中，读取不修复既有ACL。

停止调用同一个真实consumer的 `Worker.stop()`。保留默认无限任务排空及原60秒扫描；停止后不发起下一扫描，已开始线程、已领取任务及库内已经在途的领取仍按原语义完成，不取消执行中的job。随后核验注销、异步及已开同步池关闭、presence原锁释放／原driver物理关闭、主engine清理，才写服务收尾结果。客户端另持原双句柄观察实际退出0，才写 `completed.json` 并移除匹配索引。超时保unknown与原STOP，不强杀，也不把后来的成功倒填为第一次通过。

## 最终实际链

原父命令 `python scripts/accept_local_worker_control_pg.py --run`，会创建自己的PG17.11实例，禁止采用端口15432的既有占用者。默认帮助不启动资源。原根执行10927是下节的失败轮；最终原根10128实际退出0，耗时35.172秒。

- 父目录：`artifacts/local-worker-control-pg-cluster-680b8f26737d441095f4996725a85683`。
- 子链：`artifacts/local-worker-control-normal-2b8a5be9f1d2436fb6f08772a868d306`。
- 新库：`laicai_test_process_c9f954ce34a94768b8f01d0522002dba`，OID16384、owner `laicai`／10、marker `laicai-process-smoke-owner:459be8c3992b4fbca41ba7a46d7675c7`，system identifier `7700167123626015572`。

| 场景 | 实际证据 |
| --- | --- |
| 空闲停止 | 正式PS启动／停止均0；独立持有原Worker41160及launcher32284，分别退出0。 |
| 在途任务排空 | 正常 `create_task_app` 仅defer健康任务1，`check_id=7493c523-ca4c-43be-93a6-ef2b5203f69d`。原Worker35916的TCP连接映射到PG36084，真实INSERT被自有PG5728表锁阻塞；原job状态doing且绑定consumer2。 |
| 短等待后继续 | 第一CLI49432以0.25秒等待参数退出1，实际总耗时约0.391秒，stdout0字节／stderr34字节的固定CRLF错误行；不是0.25秒启动SLA。09:41:28.729144 UTC双原进程仍活、presence／consumer保留、completed不存在。第二CLI30908先启动等待，09:41:29.032688释放原锁后正常退出0；原STOP及首失败收据SHA不变，原Worker35916／launcher46780均退出0。 |
| 独立重启 | 新Worker29372／launcher3408、不同UUID／presence／consumer3，正式PS再次停止0；原job、健康行及三个原事件完整保持。 |

单一健康任务只出现 `deferred→started→succeeded` 三个事件，原args和调度字段保持，attempts按库本来语义由0变1，重启后仍1。只看 `ON CONFLICT` 后一条健康行不足以证明唯一执行，因此同时封存原job及全部事件。

原PG字符串的健康行 `completed_at=2026-10-24T17:41:25.082783+08:00` 是该事务默认时间，早于真实释放表锁，不据字段名称解释成应用完成时钟。它和三个事件均落在本次实际运行内；原成功事件为 `17:41:29.044944+08:00`，晚于释放锁，原job／客户端结果与此独立核对。保留原时区和JSON字符串，不回写或反转这些时间语义。

三代扫描均绑定各自Worker UUID.hex，正常完成其首周期；六个来源开关关闭，研究模式下金融扫描按原策略跳过。正常空扫描另写四个运维键：注册游标严格 `''`、两个预测游标严格 `'[]'`、注册扫描时间使用原UTC格式，落在同代registered扫描记录开始／结束之间。它是生产者开始时钟，不是提交时钟、行情或预测成功。

完整69表、106项保护及13条序列均封存。只有原健康任务／事件、健康行、Worker登记／注销与精确扫描运维键按预期变化；其余业务表、保护、序列定义与无关序列运行状态保持。三次登记序列1／2／3，任务序列1、事件序列3，无隐藏额外推进。全部7个PS／CLI原进程分别保存实际stdout／stderr和原终态，共6次退出0、原短等待退出1。

1832项源码初终封存一致，包含三份Worker PS、原runtime helper及独立父入口，不能仅凭后端文件hash代替PS。三组原双句柄退出、私有5类控制原件、逐代日志、原job与全部PG JSON字符串、候选与最终收据均重开核验。原PG34740、initdb14764、pytest43376、smart-stop37112退出均0；自建库名和OID消失、系统三库恢复基线。保留数据目录，成功轮临时凭据已删除。

| 最终原件 | SHA-256 |
| --- | --- |
| 父receipt.json | `6b18c841758e8e018bc14bd84867cfafea8fcacf4ec9c25477fb9fbdadda47ea` |
| 子receipt.json | `d47e4d2366b14a2857c1346c6340e841873127629a558c8c2405cc70aff8d295` |
| 原JUnit | `a26f86e15dfc645b5191d4af04cf983b5b182e9f413c8b6ec900806c8a80a871` |
| 相同的source-initial／final.json | `40b0f232b8aa2ad81d8cc3d099142750ed75826a8a6f98a58aadd98c401fe3ac` |

## 回归与失败保留

- 原Worker／新控制专项149项通过，包含旧122项；真实async job及线程的纯测试排空不冒称实际PG扫描阻塞。新PS专项119项通过，实际Python prepare／ready／完成shape跨PS验证，两模式均覆盖。脚本三文件组合实际306项，含119新PS、83新父入口、104原API父入口；另一353项父组合包含原166项，均重叠，不能相加。
- 辅助采证器最终45项通过，默认PG项明确跳过；包含原短失败保留、事件／attempts、精确运维字段和JSON数组封存回归。完整非集成后端23320通过、5条件跳过、1480未选中，原35401退出0，300.90秒；XML为 `artifacts/local-worker-control-backend-full-first-20261024.xml`。专项包含于全量，不相加；前端未变，本轮未重跑前端构建或浏览器。
- 最终11个Python文件Ruff／格式、三PS语法与业务强杀缺席检查、diff均通过；记录 `artifacts/local-worker-control-static-final-20261024.json`，SHA `d19c8212755fb4d7e97a94163c8ba133cab4da3e769cf5ec0119f7daa1a4f04f`。全量XML SHA `a66b163310c3d0e4f8462198278aa54f4fcdbc74085f64052ec2b333afbaa794`。独立只读重放原4bdc37退出0，另存父目录 `independent-audit-prd-gap-20261024.json`；它重验原件，不替代实际运行与原退出证明。
- 首新PS测试109通过／10失败是单元素管道被自动解包的测试输出错误，修正后119通过；原XML保留。最初后端141通过／4 fixture错误同样保留，再修正fixture注册并补负控后149通过。最初采证器纯测试采用错误的attempts0成功oracle，旧绿记录不作为产品证据；按实际SQL成功计数1修正后另验。
- 首实际父 `local-worker-control-pg-cluster-4d19ccb86cd64bbc8b97798d9b5a2cc7`／子 `local-worker-control-normal-a111c9cc4a554e9a9fd59d9e869c9ab6` 保持unknown，原10927退出1。正式PS启动0，但父pytest无业务URL，采证器不应调用要求当前目标的公开ready；现改为读原票据并独立核双句柄，PS启动本身的两次当前ready仍保留。
- 首轮另行停止的原CLI退出0并形成自己的完成证明，后续审计曾因PG tuple／重开JSON array比较及遗漏四个正常运维键拒绝；原审计退出1，不倒填通过。独立补件 `post-unknown-independent-stop.json` 和原17ff13退出0只证明后来的自有资源收尾。旧库 `laicai_test_process_0c6eba9a0bc34a6c993e8d003206a49e`、数据和凭据保留；其原父PG退出字段仍null，后续新持PG句柄smart退出0单列。最终通过轮使用全新库及system identifier，没有复用或重标旧结果。

## 后续边界

本轮没有API／浏览器、活跃monitor、真实来源、金融任务或模拟授权变化，也未触碰日常0033。实际任务drain已验；扫描线程真实数据库阻塞、60秒第二周期、多日、完整队列及整体T18／T19／T20仍待独立验收。无控制票据的旧Worker不能被该入口收养。
