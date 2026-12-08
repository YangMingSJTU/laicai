# 本机API合作停止：有限验收

日期：2026-10-24；当前结构：`0045_stock_cash_evidence`。本轮完成Windows正式API的合作停止入口；Worker、活跃monitor线程、多日运行及日常切换仍是独立范围。

## 使用与行为

```powershell
pwsh -NoProfile -File scripts/start-backend.ps1 -Port 8000
pwsh -NoProfile -File scripts/stop-backend.ps1 -Port 8000
```

需要PowerShell7及本项目虚拟环境。启动仍要求明确数据库配置、当前迁移及原有runtime／就绪／进程身份握手；不会迁移、热重载或停止占用者。启动生成的私有控制目录位于 `%LOCALAPPDATA%\LaicaiApiControl`，按仓库和端口定位，随机能力只留在私有文件，不进入argv、普通日志或公开runtime。

停止读取原启动票据，持有原server及venv launcher的原生句柄，核验PID、100ns出生时钟、镜像和端口归属，再提交唯一原STOP。原API通过正常Uvicorn路径排空请求和应用lifespan；保留原无限drain，不缩短业务60秒周期。当前源码、数据库配置环境或数据库ready变化不会替换原停止身份。

应用收尾结果与外部完成证明分开：原服务只有在正常shutdown返回、严格lifespan标志、连接归还／dispose及无关闭错误后才写结果；停止客户端还须观察两个原进程各自实际退出0及端口释放，才写独立完成证明。客户端超时保留unknown、原STOP和进程，不Kill、不以端口空或日志文字补退出0。

该入口只停止API，不停止Worker、PostgreSQL或前端。无票据、错能力／出生／镜像、外来端口或缺失终态明确拒绝；不收养旧后台。普通无控制的前台 `python -m laicai.server` 仍可用Ctrl+C。缺少控制定位或原退出观察时不能补造正常完成；没有为此新增HTTP停机口、迁移、依赖或真实业务许可。

## 实现与专项

- `platform/local_control.py`：私有权限／严格JSON、原子文件、原生进程与端口、原启动绑定和完成证明；读取不修复既有ACL。
- `laicai.local_control`：安全CLI，先配置安全日志再导入运行时，stdout只出闭合协议，stderr固定失败码；帮助不启动资源。
- `server.py`：仅在真正started后的正常tick接收控制，避免startup提前返回跳过shutdown；结果不自证最终原生退出。
- `main.py`：非取消monitor异常不能被 `gather(return_exceptions=True)` 吞掉；仍在finally尝试dispose／清身份。连接池ERROR只在dispose窗口影响收尾证明，不拿此前普通请求503判关闭失败。
- PowerShell：保留原启动30秒及前后身份核验；不再对业务API调用Kill／Stop-Process。原 `backend-runtime-check.ps1` 短配置CLI超时处理保持不变。

| 原始检查 | 结果与范围 |
| --- | --- |
| 后端全量 | 23247通过、5条件跳过、1479未选中；原7671退出0，301.67秒 |
| 控制及收尾专项 | 80项相关回归通过，含原server／monitor与新的关闭失败负控；Windows原语使用显式替身 |
| PS／runtime专项 | 306项通过，含真实Python prepare公共返回shape跨语言检查与假CLI管道互操作；未冒称正式服务 |
| 正常链辅助 | 39项纯检查通过、1项PG明确条件跳过；严格LF／CRLF、端口与原件重验 |
| 父启动器 | 新104项与原166项共270通过；只是假进程／文件，实际资源见下节 |
| 最终静态 | 17个Python文件Ruff／格式、3个PS语法及业务终止调用检查、diff检查通过；原runtime helper未改 |

全量原件为 `artifacts/local-api-control-backend-full-first-20261024.xml`。PS原32hex启动标识曾误按36字符UUID验证，真实公共formatter跨语言回归先红后绿；旧Kill静态断言也按新语义最小更新，原身份、就绪及预算断言保留。各失败XML未覆盖，没有通过增加超时掩盖失败。前端源及构建未变，本轮没有重跑或冒称新的浏览器验收。

## 最终正常服务原件

父目录：`artifacts/local-api-control-pg-cluster-c3609b0093004fa29643ae1eaccd9044`。

实际链：`artifacts/local-api-control-normal-11e7e71474a94532a14a2443b2a75262`，端口8051。原68511退出0，父收据passed，60.281秒；用例47.478349秒，原JUnit1通过／0跳过。新拥有TEST库从当前迁移创建，全部来源／auth／monitor开关关闭，没有Worker。

| 场景 | 实际行为 | 用时 |
| --- | --- | --- |
| 正常 | 正式PS启动，实际runtime／ready／watchlist，再正式PS合作停止 | 10.563806秒 |
| DB不ready | 六字段身份核验后仅限制该新库连接、终止明确归属本API的空闲连接；实际ready503，正常停止后恢复原允许连接状态 | 10.152006秒 |
| 源码与环境变化 | 创建唯一自有且未导入的71字节probe，实际两次expected指纹不同；拒绝采用旧实例，原runtime不变；停止使用dummy数据库环境仍成功，校验后只删除自建probe | 16.412246秒 |
| 在途请求 | 自有事务锁真实watchlist读取；短停止原unknown、原双进程仍活；再次等待并释放原锁，原HTTP200，正常收尾且原STOP不变 | 10.200793秒 |

12个原顶层PS／CLI子进程均保实际句柄及退出：10个0、拒绝复用与短超时各1。它们不是全部后代进程的枚举。另四个API各有独立server／launcher原句柄，两者均实际退出0；私有结果及完成文件与原启动／STOP摘要逐项绑定。

15份实际HTTP正文共2719字节，14个200、一个503，原头、字节及SHA保存，无header-only代填。四阶段各自69表、106项保护、13序列定义／状态停止前后保持，跨阶段也一致；实际目标／OID／owner／marker来自独立SQL及socket归属检查，不从runtime目标哈希推断。

D场景原GET实际等待0.879464秒；短CLI配置等待0.25秒，包含解释器启动的实际用时0.514090秒，不能解释为生产drain SLA。原返回exit1、stdout空、stderr精确31字节CRLF；当时双原进程仍活、completed缺失。后一次CLI等待退出0，原GET200。首timeout收据SHA与原STOP摘要在最终和独立重开时保持，未倒填首命令成功。

最终1823项源码初始＝结束＝当前，**明确包括** start／stop／backend-local-control／backend-runtime-check四个PS原字节摘要。暂时probe的创建、原件及删除单独记录；初终相等不冒称中途没有预定测试变化。四份生产Python与前述全量时相同，后续只增强验收器PS封存及其测试。

父原initdb／pytest／pg_ctl／postgres四个Popen退出均0。唯一自有库OID16384、owner OID10、system ID `7700153213541798384`；原名／OID不存在，系统三库前后基线一致。PG以smart停止，数据目录保留、临时密码文件删除。控制原件留私有目录；能力不复制到公开日志。候选及最终原件分别重开后才允许自有库清理，未知分支不清库。

## 首unknown与8050候选

首父 `local-api-control-pg-cluster-f4c8866e69d3493794b79ec0d3e4d1ba` 与首链 `local-api-control-normal-9ac8511bd7ac4a3f81bed6189241cd32` 保持unknown。原8979退出1；已完成前三阶段，D在精确错误行检查处失败：实际Windows CRLF被验收器误要求LF。失败finally释放原锁后原GET返回200，但D没有封存原双进程exit或completed，不能补标。

后续独立审计确认自有库状态保持、allow-connections恢复且无会话，原D控制结果存在而completed缺失，原API PID该时点缺席，不能据此写原exit0。再用原PG PID／出生界／镜像／数据目录／system ID及六字段库身份独立smart停止PG；新held句柄0只属于后续审计，原父PG退出仍null。原库、数据、凭据和8049索引／控制文件保留，双unknown收据SHA不变。

只修采证器接受精确单行LF或CRLF，仍拒绝任意空白、多行或额外文本。使用新8050资源取得原31312退出0的候选：父 `local-api-control-pg-cluster-0dd10cab70d146619278ed91fea36b6d`，实际链 `local-api-control-normal-91d6d13de7e44f22b844edd57577ca8d`，四场景通过且原件保留。其1819项封存未包含PS，不倒填覆盖；随后只增强父封存四份PS，另用新8051资源取得本节最终结果。

## 复现与剩余边界

```powershell
# 选择无监听、无旧控制和同名旧日志的新测试端口；不采用日常服务。
$env:LAICAI_LOCAL_API_CONTROL_TEST_PORT = '8052'
backend/.venv/Scripts/python.exe scripts/accept_local_api_control_pg.py --run
```

实际前提为本机PG17.11、PowerShell7与已安装锁定依赖。默认帮助无资源操作；原测试220秒、总300秒预算保持，生产启动与停止脚本30秒、原SQL statement timeout3秒及原无限drain不变。0.25秒只是本次明确传入的测试客户端等待，非更短业务扫描周期。

这是WindowsAPI合作停止的有限验收：未启活跃monitor或Worker、未验证其真实线程排空／多日／全部后代，未切换日常0033、迁移或扩大真实许可。T18／T19／T20、Worker合作停止及真实受限报告403仍分别待办，不因本单元完成而整项勾选。

最终原件／源码／静态／文档检查汇总：`artifacts/local-api-control-final-checks-20261024.json`。该文件仅重开原件和当前文件，不冒称再次运行SQL、API或原生进程。
