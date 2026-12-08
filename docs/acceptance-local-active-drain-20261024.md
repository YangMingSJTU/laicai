# 活跃扫描与监测的合作停止验收

日期：2026-10-24；结构：`0045_stock_cash_evidence`。本轮仅新增隔离验收工具，正常API／Worker、金融、迁移、前端和七份正式PowerShell源码均未修改。使用已有正式启停入口，补上真实扫描线程与活跃monitor的停止证据。

## 实际范围与方法

```powershell
backend/.venv/Scripts/python.exe scripts/accept_local_active_drain_pg.py --run
```

显式运行才创建自有PG17.11实例及随机TEST库；15432／8052有任何原占用者即拒绝。新实例仅设置 `timezone=UTC` 统一原SQL字符串与指纹的显示，未修改时钟、全局PG配置或旧实例。默认帮助与默认集成测试不创建资源。用例180秒、pytest220秒、父300秒上限保持，实际原父44232退出0，总144.734秒；子流程131.315322秒。

实际链使用两个原60秒周期，先完整停止Worker，再启动8052正常API并明确启用monitor；六个外部来源开关保持关闭。固定研究模式，无金融任务、真实来源采集或模拟授权变化。

| 阶段 | 原始证据 |
| --- | --- |
| 扫描首周期 | 同一Worker的cycle1全部记录提交后，持 `platform_metadata SHARE` 锁；不阻塞元数据普通读取及队列注销。 |
| 扫描第二周期 | 原Worker50496的TCP端口7312对应PG47720，精确 `_UPSERT` 被自有PG1152阻塞。原周期实测60.015527秒；PG query_start至rollback后观察上界0.758631秒，严格小于原3秒SQL期限。 |
| 扫描停止等待 | 原短CLI退出1且原双进程仍活；consumer1已注销，原presence PG44028和锁仍保留，result／completed均不存在。第二CLI持原身份后释放锁，完整cycle2提交，六disabled／五skipped／四returned，同代全部15项、没有第三周期。 |
| 扫描收尾 | 原worker50496／launcher26472分别退出0，原STOP与首失败收据hash保持；已开池、presence及engine按正式路径收尾。原健康行、queue jobs／events均为空，登记序列仅正常推进一次。 |
| API首周期 | 正常PS启动8052，真实HTTP确认monitor的cycle1 recorded、last_commit1；健康扫描没有生成初始事件，事件序列尚未调用。 |
| 正常TEST来源 | 首HTTP确认后，复用正常研究写者提交唯一TEST blocked backfill；无provider、无队列，仅产生原研究行与原捕获来源。保留正常commit确认及完整原数据。 |
| 活跃投递 | 原API40312的TCP端口3356对应PG30768，向 `platform_task_source_deliveries` 的真实INSERT被自有ShareLock阻塞。原第二周期60.011924秒；实际HTTP为同observer的cycle2 running／last_commit1。 |
| API停止等待 | 原短CLI退出1，原双进程仍活且result／completed不存在；独立RR读取确认目标receipt／incident／event均未提交。第二CLI等待，释放锁后唯一原source形成唯一v1 receipt、incident与event sequence1。PG阻塞窗1.014035秒，严格小于原10秒SQL期限。 |
| API收尾 | 原server40312／launcher20064分别退出0，原lifespan、monitor drain及engine清理确认。原source、研究事实和首失败收据未改写；正式完成证明与原STOP分别重开核验。 |

两个原短客户端仍分别退出1，后续成功未回填第一次结果。六个原PS／CLI子进程为四次退出0、两次短等待退出1；五份实际HTTP响应均200，共2052字节正文，没有用预定JSON或只收到headers代替正文。原stderr／stdout、原控制文件及其私有副本、10份扫描进度、原SQL及TCP绑定分别封存。

未采到停止后的cycle2 recorded HTTP；唯一源投递及正常lifespan收尾不冒充该响应或监测健康度历史。没有采集OS线程TID：证据是实际executor已进入、同一正常API所属SQL阻塞和后续完整返回。

## 原时间、事实与边界

实际时钟为CPython `GetTickCount64()`／`GetSystemTimeAsFileTime()`，各15.625毫秒分辨率；QPC为100纳秒。用例封存原时钟描述，只在已证明因果的跨时钟观察及自然周期读数复用原固定31.25毫秒量化边界，不可由调用者修改。Python自身、PG自身分别保持严格时序；PG3秒／10秒阻塞上限、生产60秒、重试、轮询及新用例预算均未放宽。

PG rollback前后两次观察只是实际释放瞬间的上下界；不把后界强作生产者开始时点。原 `recorded_at=10:50:34.505554 UTC` 来自阻塞前取样，合法早于释放上界 `10:50:35.541756 UTC`。提交在释放后由“锁中不可见→同原事务阻塞→解锁后可见”证明，未改写时间含义。

原TEST来源1及v1 receipt的指纹、run、完整source、fault、capture marker起点和整个transition快照独立重算，目标事件链经正常校验器完整准入；重签名后篡改historical／reason／capture起点也拒绝。原研究事实在明确创建后保持，登记测试Instrument是唯一显式前置输入。

69表、106项保护、13序列均封存。Worker只允许精确运维元数据和一次登记变化；API首周期与最终源投递只允许对应平台表追加，研究／市场／金融等其余事实、保护、序列定义及无关序列状态保持。69表原UTC SQL JSON字符串逐表绑定指纹，保留原字符串；不把任意运维表变化都放行。

## 最终原件与清理

- 父目录：`artifacts/local-active-drain-pg-cluster-1bae2ad2189b46d58e4502748eae570c`。
- 子目录：`artifacts/local-active-drain-normal-f95088f9c49f476ebb0a9df4717794f6`。
- 原库：`laicai_test_process_f738143c4e664fce8d9be66d9f2c7c7e`，OID16384，owner `laicai`／10，marker `laicai-process-smoke-owner:77b4367859ac4f57bc1859c4ed2b97b2`，system identifier `7700184432953421264`。
- 原initdb20384、pytest44600、smart-stop30316、PG38932均退出0；自建库名／OID消失，三个系统库基线保持，成功轮临时凭据删除，数据目录保留。日常0033及其他实例未切换或修改。

1844项源码初始／结束／当前一致，含七PS。329个生产Python源与上一单元逐项相同；相对上一封存增加九个测试／父工具文件及三份此前未纳入Worker封存的原API PS，其字节均与原API验收一致。

| 原件 | SHA-256 |
| --- | --- |
| 父receipt | `d0ec7c0695349b6f665eef92f757b624228c1095a1b50b37d55fbb5fc7088109` |
| 子receipt | `3b87a03aba299cfd40f5574b115d7e69d789baecf3e0a368bb29a64fe8d26524` |
| JUnit | `ef48016ee88c433d491abebbb008c5c54f1db2b19177e54609f9a97e89e7b6b0` |
| 相同源码清单 | `10f6ea64c41dea77e58b1563f57e34cce5c81c21a558f30c47e5f4dcae5be945` |
| 独立只读审计 | `e195900dd2c0a5aacc738101900ecc94a98a7f3ccfcec95c7f2763402a9c47d1` |

## 回归与失败保留

最终相关483项通过、1项资源默认跳过，原07282e退出0；其中新子链辅助260项，含扫描179、monitor原件56及整体25，范围重叠不相加。新父入口92项与原353组合445通过；UTC参数新增后另92项通过。Ruff／格式与diff通过。未重复运行未改的整个前端或全部后端；上一生产版本的23320项全量记录仍保留其原范围。

最终九Python文件Ruff／格式、七PS语法、六个业务PS无强杀、329生产源及上一1832封存项未变、diff检查另存 `artifacts/local-active-drain-static-final-20261024.json`，SHA `f812b3a9665c9df5fe39fcb84d1f4807875380c19a8dec823116bb3caacb491e`。独立审计仅重验原运行文件和当前源，不代替原进程／HTTP／PG证据。

三次实际失败均为验收器问题，原根及原pytest退出1、父子收据unknown、PG原退出null全部保留。它们创建的Worker均已正常结束；后续独立读取原六身份／原PID出生与镜像后smart-stop PG，均另存自己的退出0，不回填旧结果。原库、数据和凭据保留。

| 原根／原父目录后缀 | 原因与独立修正证据 |
| --- | --- |
| 58578／`204d51f3ef2a46b9b4eaebe2cad814e5` | 原子进程出生时钟本为uint64十进制字符串，验收器误要求整数。实际原wire红绿后严格接受规范字符串，原native identity整数合同未改。 |
| 26721／`50eca4b7a50f4fc5995b50a9bc5935d5` | 较大进度原件误用了32KiB控制解码器。另设1MiB严格证据解码，生产控制cap未改；原144245字节scanner和十份原进度逐字节只读红绿通过。 |
| 4101／`6d3b0d490e6a4b70b055ea0891c1bea3` | 原自然周期UTC观察59.987008秒触发验收器严格60秒比较。实测原Windows时钟后复用已有固定量化边界；下界59.968750及低1微秒负控、跨域与同域边界分别测试。原第三进度只读补充审计明确不能补造原结束收据。 |

这些修正只作用于新测试工具；没有改时钟、生产周期、SQL上限、控制能力或旧原件。最终通过轮使用全新库和完整原运行，未拼接旧阶段。

## 后续工作

本有限停止范围已闭合；完整队列、非空金融、多日、恢复及整体T18／T19／T20仍按原计划推进。下一实际产品模块为[同页准备已审回测数据](backtest-dataset-preparation-plan.md)：先接固定审核配方预览与明确登记，保留H1、180分钟与禁止衍生导出的原用途边界。
