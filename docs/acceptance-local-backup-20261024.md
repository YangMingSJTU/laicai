# 本地备份与新库恢复有限验收

日期：2026-10-24（北京时间）。对应[方案](local-backup-plan.md)，属于T20的独立切片；完整T20未完成。

## 当前范围

默认关闭，有限命令负责私密归档、当前版本清单、每日周期和30天保留。恢复仅创建全新空库，成功也保留目标，不启动服务或启用来源/金融开关。本轮不安装系统计划、不触碰日常0033、历史保留库或原API/Worker。

纯合同、文件层、原生工具、数据库、协调器、CLI及验收runner分别检查。Windows DACL/文件身份和真实锁在新临时目录验证；Unix权限分支条件跳过，不冒称跨平台实测。纯工具用fake Popen，不当作实际PG恢复。

## 保留的首次失败

原runner：`artifacts/local-backup-cluster-4bcdaa2f81a84c7cbd392895a1ce04a9/`；原用例：`artifacts/local-backup-pg-bc9b29d9eb2e4b81bf0faac54398ddd7/`。

原pytest退出1，1失败；runner状态保持unknown。用例错误断言“增加一个TEST品种后目录只有一个品种”，忽略0002/0033正常迁移已有的两个目录项。实际只读核验为目录3、自选1、审计2。产物止于原类型目录，没有调用产品initialize、dump或restore，因此不据此判定产品备份失败或恢复成功。

修复只调整验收：先保存迁移基线，验证测试seed的精确增量，其它表/结构/序列保持；增加闭合阶段及静态失败诊断。生产逻辑不为此改动，复验使用另一全新测试实例，不复用失败源库。

原失败实例随后由主代理独立清理，补件 `cleanup-after-original-failure.json` 保留在原runner目录：名字/OID/owner/marker、实际数据目录和postmaster身份核对，0会话后普通DROP仅该自建TEST库；系统目录回原。pg_ctl smart退出0，持有的原服务器身份句柄确认退出0，端口空闲，临时私密口令文件删除。原receipt/JUnit不改为成功；仅可重建测试数据被删除，测试脚本和失败原件保留。

## 第二次验收记录失败

原runner：`artifacts/local-backup-cluster-1a7b7dced4dd443c879aa73ee2f4ad99/`；用例：`artifacts/local-backup-pg-4276ff10a1bf4ec59087068609ee9484/`。原pytest退出1，阶段`migrated_baseline`，仍未调用产品initialize/dump/restore。

只读实查完整snapshot含13个超出JavaScript安全整数范围的序列上限，测试记录器误用公开合同的canonical而拒绝。仅验收原件改用精确整数JSON，不转float、不截断，不放宽生产合同；manifest显式转已验证JSON tree。原红测保留，第二失败源同样按原名字/OID/owner/marker和原服务器句柄独立正常清理，补件仍为`cleanup-after-original-failure.json`，原失败不改标成功。

## 最终通过结果

| 范围 | 实际结果 | 原件 |
| --- | --- | --- |
| 最终完整非集成后端 | 20,791通过、5条件跳过、1,457未选中；537.47秒，原进程59847退出0 | `artifacts/local-backup-backend-full-final-20261024.xml` |
| 最终专项纯测 | 607通过、3个Unix分支条件跳过、1集成未选中；37.01秒，原进程98343退出0 | `artifacts/local-backup-pure-final-20261024.xml` |
| 新0043原生PG恢复 | 1通过、零失败/跳过；原JUnit15.302秒，用例14.757秒，原runner44038退出0 | 下述新cluster和case目录 |
| 独立实际归档读取 | ZIP CRC、375资源逐字节大小/SHA及内部release清单通过；fresh CLI inspect退出0、169字节成功stdout、无stderr、不连接数据库 | 用例目录`independent-read.json` |

专项中的528个后端通过项包含在全量中，79个runner纯测另选；不把607与20,791相加。全量的另外2跳过是既有真实公告进程opt-in；两条第三方弃用warning保留，不升级依赖或隐藏警告。会话检查补入前另一次完整候选20,770通过、5跳过保持原`local-backup-backend-full-candidate-20261024.xml`，不代替最终版。

最终runner目录：`artifacts/local-backup-cluster-dc16aa1e99114eaaa67fd670e608eb4f/`；原UTC `20:05:08.728709–20:05:29.732059`。最终用例目录：`artifacts/local-backup-pg-22145c3910804f52be9d71b27db70237/`，15个阶段原件完整。

- 源库`laicai_test_process_91ba7e51867a4a778883ec815fc98f22`，OID16384；目标`laicai_test_restore_a27285bb89ff4810b966facca4fd9b1a`，OID17979。仅这两个新TEST库，均实测66表、100正常保护、13序列。
- 保存迁移基线及原目录两行；TEST seed仅品种+1、自选+1、审计+2，原两行全字段及其它64个逻辑项/结构/序列保持。非空范围是目录、自选和审计链，不是账户/财务链。
- 停止自身写入者后，源前/后、目标前/后、额外schema清理后及会话检查后完整指纹相等，包含13序列实际状态的摘要；逐个原值没有另存为JSON，不能从摘要重建。三个队列类型定义另有独立原目录对比。两条审计原件及原链保持。
- 全新`template0`目标实际执行原生dump/restore；8次原工具结果均退出0，版本17.11。透明包装只保存原ToolResult及实际UTC，不冒称独立OS出生观察或正常CLI写入链。
- 实际`pgx`额外schema被拒绝，普通清理后完整源指纹回原。额外真客户端backend33616存活时验证拒绝，关闭后同descriptor/同参数hash、同原deadline验证通过；目标完整指纹不变。只是点时准入，不阻止检查后的新连接。
- 归档`9961c39221e64272ab1a216624bc512e`保留；dump446,973字节、ZIP1,682,025字节，六文件实际SHA与manifest一致。ZIP含375实际资源加`release.json`，确认迁移配置、锁文件和原dist在内，没有依赖目录、测试产物或`.env`。
- 产品恢复先报告保留目标、未启动服务；仅独立验收在全部比对后普通DROP自身两个TEST库。原initdb33808、pytest41072、pg_ctl24412、postgres21172均退出0，smart停止，名字/OID/会话和端口空闲分别核验；私密口令文件删除，归档及停止的测试数据目录保留。
- 896个原source输入首尾相同；最终DB模块SHA `8e5f6def2f9aa8b036838fe7cc8a1aa32106dba10f4f26af101861c207943db0`，并在ZIP实际内容中独立核验。没有迁移、金融计算或前端改动，没有日常切换或系统任务安装。

ZIP保存备份时的实际375资源。成功后README/TODO/AGENTS及本文另行同步；其中README在ZIP清单中，原副本不重写为验收后的新版。896个source端点不包含这些说明文件，不能混称最终工作区全树持续不变。独立审核重算审计链、六份指纹和完整资源清单，端点相等仍不证明期间连续不变。

主要原件SHA256：最终后端XML `df1ebcbfcf80e327f107474c507410061835097a940d99c9e0d8d801b02be767`；cluster receipt `408061f9742e99a48b3ee2b3692b5cd06f08c9109f75b42a46d00ff6438f700e`；PG JUnit `7dcd3300c3613457a15e686e7d50213cb0cc1bc7d7f9f727fb6ce3dd82cf31e6`；dump `f86d07a7b9b0035daf12350fb32c46080c72030be5adc648140d7cd292205089`；ZIP `85680accf2de9130d3b37daecfb307f0fb0bf528da17153eb7e625276d255928`。

## 不能推出的结论

同一个源RR导出快照贯穿dump，只对该快照内行数据作一致性声明；在线序列状态没有同样MVCC保证。有限验收停止自身写入者后另比完整序列状态，不推广成在线瞬时一致。

原生工具输出只存大小/SHA。合作式SQL预算不等于硬socket时限，接收后的字节计数不等于峰值RAM上限。恢复守护连接阻止普通删除/改名，不抵抗管理员强制操作或同角色恶意并发写入。

本次不是正常TCP/API/浏览器/Worker恢复链、非空财务重放、多日自动调度、镜像离线重建、密钥恢复、登录/TLS或完整T18/T19/T20。包内不含口令、全局角色和实际镜像；原本机保护许可不能复制后改绑新OID。
