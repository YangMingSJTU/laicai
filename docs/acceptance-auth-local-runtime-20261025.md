# 密码模式本机启动验收（2026-10-25）

## 结论与范围

当前 v2 已接通开启密码后的标准本机启动、原实例复用、状态核验和合作正常停止。公开身份仅增加非秘密访问策略指纹；密码 verifier 配置和独立机器凭据保留在原用户私密票据／进程内。机器凭据只认证两个固定 GET，不能登录页面或读取业务资料。设计见[方案](auth-local-runtime-plan.md)。

新建0045测试库的正常 PowerShell／真实 TCP 三代进程链、独立审计与完整非集成后端回归已通过。不修改日常0033或真实凭据，不启动 Worker、来源采集、金融模拟、系统任务或公网部署。没有新迁移、依赖或冻结金融计算变更。

## 当前实现

- Expected／Runtime 严格采用 v2，分别五／八字段。设置页仍仅按钮读取、仅比较结构版本，原展开区显示策略指纹。
- 私密 launch 绑定有效认证配置和独立随机256位 `probe_key`，与 STOP nonce 分开；公开 prepare／ready／stopped 仍是四／七／六字段，不输出这些秘密。
- 新启动与复用均通过拥有原票据的 `probe --port`，原生双句柄、唯一监听者及当前源码／结构／配置目标／认证配置前后复核。内部依次真实读取 runtime、ready、runtime；不调用旧匿名握手。
- 固定IPv4网络读写逐步设置同一剩余期限，保留单请求三秒／整轮九秒与启动三十秒预算。头和正文各最多16KiB，明确长度、严格JSON响应，拒绝重复头、分块、压缩和重定向。没有隐藏线程或超时强杀。
- 只允许精确原始路径的两个 GET，核实际回环 peer、ASGI server、Host、Origin，无 query／请求体／浏览器凭据／转发头。生命周期结束清除 key。普通关闭认证请求保持原行为。
- 正常停止仅认原私密票据和原进程，不读取当前认证配置、源码或数据库就绪；当前环境非法仍能停止原实例。未知结果不改标，不强杀或接管占用者。只保留一个当前v2协议。

## 验证

| 范围 | 原始结果 | 记录 |
| --- | --- | --- |
| 后端协议／机器认证／网络分片／旧入口回归 | 390通过，18.55秒；原f64112→80d162 exit0 | `artifacts/auth-runtime-backend-final-20261025.xml` |
| PS严格协议与启动双probe | 198通过，5.25秒；原558ae0 exit0；包含于脚本回归 | `artifacts/auth-aware-start-ps-final-20261025.xml` |
| 脚本完整回归 | 1652通过，42.90秒；原25421→d59c6b exit0 | `artifacts/auth-local-runtime-scripts-complete-terminal-20261025.xml` |
| 独立证据器纯测 | 77通过，2.97秒；原8061bf exit0 | `artifacts/auth-local-runtime-independent-pure-frozen-20261025.xml` |
| 前端解析／设置／App | 147通过；原14723→7cdc49 exit0 | `artifacts/runtime-access-policy-v2-green-20261025.xml` |
| 完整非集成后端 | 24140通过／5条件跳过／1485未选中，328.06秒；原69960→147958 exit0 | `artifacts/auth-local-runtime-backend-complete-20261025.xml` |

这些范围重叠，不相加。脚本全量后的最终网络运输变更另经390项定向、本轮正常链及完整后端核验。五条跳过为三项Unix文件权限和两项显式真实公告进程开关，不计为通过。前端构建原89158→d815cd exit0；全局ESLint／Prettier原76318→21be6a exit0；相关Python Ruff／格式及PS语法检查通过。没有本轮真实浏览器／四宽视觉验收；新行沿原展开区及折行样式，不能借此前图片冒充当前效果。

首轮脚本回归仅保留JUnit1652通过，主线程误未收原会话终态，不能从XML推定exit0。原件和 `artifacts/auth-local-runtime-scripts-first-terminal-uncollected-20261025.json` 保留；上表是后来独立完整运行的原终态，不改标首轮。

## 新建测试库的正常链

正式命令：

```powershell
backend/.venv/Scripts/python.exe scripts/accept_auth_local_runtime_pg.py --run
```

默认 help 与非法参数不分配资源；实际入口只承认固定8055和新自有TEST集群。原 exec b61b93→session97721→6f5b84 **exit0**，输出 `AUTH_LOCAL_RUNTIME_PG_PASSED`；父范围95.109秒，是有限实测，不是启动SLA。

父记录 `artifacts/auth-local-runtime-pg-cluster-19e640370793468f909da9bcf2061c5a/`；用例记录 `artifacts/auth-local-runtime-normal-59e52bbe6a9d44ddafc0f07b1cad1d30/`。

数据库身份：`laicai_test_process_8a31e2bbfe7846b38482c1762d262b23`，OID16384，owner `laicai`／10，marker `laicai-process-smoke-owner:01db8a839f984d108ae7eea1589ad34d`，system_identifier `7700476950485851004`。只承认该新集群、该名字／OID和原所有权；不是配置目标摘要替代实际PG身份。

三个阶段为密码模式、同配置密码重启、关闭认证模式：

1. 三次正式启动、三次原实例复用、三次正式停止均原退出0。当前配置分别改 verifier、origin、mode、database target 时四次拒绝复用，原进程仍活且原身份不变；不宣称已区分每个内部拒绝错误码。
2. 开启密码时匿名 runtime／ready／watchlist 都401；正确窄凭据只可读取原runtime和实际就绪，业务请求401。正常用户登录后可读取原runtime和空自选目录。
3. 重启使用新实例和新key；原用户Cookie及原机器key在完整正常目标／Origin输入下均401。关闭认证时普通请求正常工作，未使用的非法origin／verifier不影响该模式。
4. 每次停止都故意将调用终端的认证与数据库配置设为非法，仍按原私密票据正常收尾。三个server及三个venv launcher的原生持有句柄全部确认exit0；STOP／结果／completed原件分别保留并重验。没有 Kill。

共13份原PS命令收据，九次0、四次预期非0；20份**手动采证**HTTP，10份200／10份401。19份实际正文落盘并校验字节／哈希；登录成功响应只保留实际长度和哈希，正文与Set-Cookie明确省略，不保存密码、Cookie、CSRF。内部启动probe请求没有逐份原始HTTP落盘，不能把20称为全部流量。

落盘正文3548字节，加登录实际接收但不落盘的185字节，共3733字节；不得用保存的哈希冒充可重开的登录正文。

源库全69表／106保护／13序列在各阶段后及结束时与初始指纹一致，包括精确大整数与三种队列类型。无非空金融事实；数据库就绪不证明金融计算、源覆盖或Worker。1907项源码／锁／前端输入／四PS初终一致，构建为先决条件，没有本轮浏览器加载证据。

候选收据在清理前重新打开、核原正文／命令／私密控制原件及完整矩阵后才允许清理。pytest、initdb、pg_ctl和原postgres全部exit0，测试库名／OID缺席、原系统库目录不变；PG smart stop完成，8055／15432无监听，临时初始化密码文件已删除。集群目录与原件保留，不是数据库恢复验收。

## 原件与后续边界

父收据SHA256：`a24f56baac8fed9ef0967e1a3381024be3a8c35fcd424475328ef57e63ad61a7`。用例收据SHA256：`c0668874eb4bf4654b4c5a238d73099abc2d36b5773716203ea7ad7a43f46136`。后续独立审计只新增补件，不改这些原件。

独立 `parent/independent-audit.json` SHA256为 `24b1153a67efb1d027ab4244a266055568a8c7d3ff63d60dbb5d25a8a5100ad2`：重开全部92份用例原件、15份私密控制原件及完整矩阵，核1907项初终与当前一致、实际初始化密码文件缺席和原终态。三组私密key／配置指纹只在内存扫描，有限verifier格式扫描均零命中；不是未知秘密全覆盖证明。其文件重验退出0不替代主线程原实际链exit0。

本单元不覆盖真实凭据轮换、认证配置独立恢复、TLS／代理、登录持久审计、Worker或多日稳定性，也不切换日常服务。完整T18／T19／T20及真实前瞻来源／用途许可继续保持未完成。
