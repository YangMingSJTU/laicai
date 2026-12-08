# 正常市场服务性能有限验收

日期：2026-10-23。本有限单元验收通过，方案见[正常服务性能计划](market-tcp-baseline-plan-20261023.md)。范围是一个已准入股票的正常采集命令、正常TCP API及实际构建页面，不替代完整PRD性能、容量或持续运行验收。生产代码、构建、依赖、迁移和来源／金融许可均未改变。

## 测量边界

新建并迁移自有随机TEST库，使用0040／62表／91项保护／13序列。准备期只启用股票日线展示，正常一次性CLI自行核查到期并采集，不注入价格、时钟或替代来源。HTTP阶段七个开关全部关闭，正常8046 API直接提供原dist；不经过日常服务，不启动Worker、监测器或金融处理。

三个接口各预热3次、保留20次完整TCP响应。计时从连接到完整正文读取；校验、哈希及文件写入在计时外。P95取20样本中的第19项，失败或不足样本不产生有效百分位。

四宽各5对首次打开与同Context实际重载，共20个新Context、40个文档。保留默认动画、原生Date／performance／rAF；记录主价与日期DOM、首次非空曲线及下一rAF，另存自然视口几何。首次像素不是动画完成、首屏整图或屏幕合成。截图在计时与正文封存之后等待180ms和两帧，仅用于视觉检查，不宣称检测到动画终态。

没有HTTP拦截或缓存覆盖。原API仍no-store；CDP的线上304、浏览器缓存representation与Playwright合并200分别记录，重载本身不算缓存命中。“已缓存市场页”的PRD层级未定义，本轮只报告实际观察。

## 边界回归与原失败

初轮纯测试69通过／6失败，包含未知结果诊断、原异常实例及UTC测试准备问题；失败XML保留。补齐有限诊断与保留原TOP未知异常，并修正测试准备后，83项通过。首轮相关回归205项通过，无真实资源；这些范围与随后85／207项重叠，不相加。

首轮真实命令会话81486退出1，父PID50072。正常CLI子进程50656输出published，两项created均true，原poll／wait均0、Job关闭为0、未强制终止。随后工具把通用 `queue_schema_version` 一并交给只接受日线三键的decoder，抛出校验错误；API与浏览器尚未进入验收。原库差量为两张日线表各0→1、metadata1→4及正常品种能力变更，原结构／保护／13序列保持。

该轮未在后续校验之前归档已核原始collection，不能补称来源原字节齐备或全链路通过。原工件为 `artifacts/market-tcp-baseline-20261022T213059Z-21b22ab805a24800ae1b7d3ba0e7f308/`。独立只读核对确认其库名／OID1187022与会话均不存在、50656不在、8046无TCP状态；见该目录新增的 `cleanup-independent.json`，原失败receipt未改。

两个新增真实红测分别复现严格decoder与后续失败丢失原collection。修复仅投影日线三键，保完整metadata键集／旧值护栏；原collection／publication在验证后立即封存，再执行后续校验。原两项失败保留于 `artifacts/market-tcp-baseline-support-metadata-red-20261023.xml`。修复后85项纯测试与207项相关回归通过，报告分别为 `artifacts/market-tcp-baseline-support-final2-20261023.xml` 和 `artifacts/market-tcp-baseline-related-final2-20261023.xml`。

## 第二轮真实链路与缓存观测

第二轮原命令会话68117退出1。随机TEST库OID1188487；正常CLI 20260完成192行原始批次和准入发布，原collection／publication已归档。正常8046 API通过自身runtime与目标指纹核验后，三个接口共69次真实GET均返回200／no-store。独立复算的本机P95依次为目录29.6ms、市场摘要159.1ms、股票日线139.9ms；原始正文与各自计时完整。读取前后62表／91保护／13序列均不变，678源文件和25构建资产映射不变。

四个浏览器节点均完成首个冷文档，随后首个重载失败：实际是4个冷文档完成和4个重载尝试，不能算40文档通过。7个静态资产已有 `served_from_cache=true`、传输长度0，却同时报告 `hasExtraInfo=true` 而无线上事件；HTML和11个API响应的线上200事件完整。Playwright自身也处理这一已知缓存误旗，见[其官方实现](https://raw.githubusercontent.com/microsoft/playwright/main/packages/playwright-core/src/server/chromium/crNetworkManager.ts)。这是验收工具等待条件的问题，不得填造200／304或调整产品缓存策略。

修复限定为已知资产的同Context重载：保留原wire=null，要求实际缓存标记、完成事件、非SW／prefetch、当前实读正文与本对冷文档及manifest三方SHA一致。API仍不得缓存或304，非缓存缺少线上事件仍失败，不增加原5秒等待。原失败工件保留于 `artifacts/market-tcp-baseline-20261022T213856Z-6471f983458e40c3a0192d58b2ba705c/`，尚不能宣称该轮重载正文已归档。

CLI原poll／wait均0，browser原poll／wait均1，两者Job关闭为0且未强制终止；API仅精确自有句柄停止，不能称优雅退出。21:46:54 UTC独立只读核对库名／OID及会话均0、20260／20528／50196／42436不在、8046无任何TCP状态，另存 `cleanup-independent.json`，未改原失败receipt或日常服务。

## 最终回归与真实结果

缓存例外新增21项后端边界回归：原17项中10项确实失败，保留 `market-tcp-baseline-support-cache-wire-red-20261023.xml`。随后3项在修复后才执行，虽原计划文件名含red2，实际为green，不冒充红测。最终106项纯测试通过；相关回归228项包含该106项，不相加。前端测试专用predicate43项通过。Ruff／格式、严格TS／ESLint／Prettier、默认跳过及两种仅收集检查通过；未重跑既有全量生产回归。工具未放宽原45秒测试／5秒等待／410秒整体期限。

最终原命令会话16591退出0，pytest报告1通过／73.88秒；浏览器原runner为4个执行节点通过、零跳过／重试，不能把40文档另算40个runner测试。工件：

- `artifacts/market-tcp-baseline-command-20261022T215156Z-b022e2205f1242dab453c1fbb7a3d4ad/`：原命令、退出、680源文件和25资产的前后摘要；当前文件再次独核一致。
- `artifacts/market-tcp-baseline-20261022T215158Z-9afb87321fc5440ca10692d9b197cf02/`：原来源、69次HTTP、四份proof／40文档、8PNG、全库读取指纹及清理收据。

新库OID1189954。正常CLI原批次192行，2026-01-05至10-22；事实／收据／证据、首ordinal1及刷新时序独立复算通过。三个接口69次200／no-store，完整正文共1,241,425字节；20样本rank19的P95为目录32.0471ms、市场摘要169.3991ms、股票日线141.0233ms。来源只改变预期四表与metadata1→4；所有读取前后62表／91保护／13序列完全一致。

每宽5对文档，P95 nearest-rank5即本组最大值；以下仅为这5次观察，单位ms，不推总体分布：

| 视口            | 冷核心DOM P95 | 重载核心DOM P95 | 冷／重载首曲线像素 P95 |
| --------------- | ------------: | --------------: | ---------------------: |
| 1440×900        |         684.2 |           399.9 |          1012.0／712.0 |
| 1024×768        |         540.3 |           414.6 |           871.8／721.8 |
| 390×844         |         534.7 |           459.2 |           863.4／784.4 |
| 305×844工程伴随 |         516.0 |           462.6 |           859.7／788.3 |

40个原文档有独立UUID／timeOrigin；冻结源码每对新建Context，未另存独立CDP-context-ID。核心DOM≤首曲线像素≤下一rAF；下一rAF最大1026.7ms。30个窄宽文档的图表在自然首屏之外，不能称首屏整图。390px组的重载中位数并不更快，不以缓存命中承诺稳定提速。

760份实际响应正文的base64／SHA均复算：620份success_bytes、140份cache_representation_bytes。440次API均线上200／no-store／无缓存；40次HTML线上200；20个冷文档各7资产线上200，20个重载各7资产实际缓存命中、encoded0、wire=null，冷／当前／manifest三方SHA相等。实际线上304为0，不虚构重验证。四次bootstrap的原runtime正文另核。原page_errors／request_failures／rejected为空，但没有console.\*采集器，不声称已证明控制台零错误。

8PNG已核原摘要／尺寸并逐张目视。1440下主价、日期、来源与曲线同屏；1024及两窄宽保留自然下滚，主价1,318.49、2026-10-22日期及独立展示口径一致，未收到的PE／分红显示缺失，不补零。两次截图为本宽c1／w1代表，不证明全部交互或动画终态。

CLI35732与browser39692的原poll／wait均0、Job关闭为0、未强制终止；API44088／50444精确自有句柄停止确认，不称优雅退出。独立维护只读检查库名／OID及会话均0，自有父子进程均不在。8046曾剩4个PID0的TIME_WAIT，未操作，随后所有状态自然消失。日常六锚的PID／原创建时间／路径和三监听保持；这不是日常业务全指纹或HMR版本证据。详见最终目录新增的 `cleanup-independent.json`，未改原receipt或日常0033。

## 复验入口

默认 `uv run --project backend pytest backend/tests/test_market_tcp_baseline_live_pg.py -q` 明确跳过、不创建资源。在独立Shell中显式开启 `LAICAI_MARKET_TCP_BASELINE=1`、`LAICAI_E2E_DATABASE_ISOLATED=1`、`LAICAI_STOCK_DAILY_SOURCE_LIVE=1` 才实际运行；另安全注入 `LAICAI_MARKET_TCP_BASELINE_TEST_ADMIN_URL`，不得写入文档、命令参数或日志。它必须为本机15432／laicai用户、精确占位库名 `laicai_test_market_tcp_baseline_admin` 的无query psycopg URL，不含PG覆盖；测试自行从维护连接新建随机自有库，不复用该占位名或旧业务库。先准备当前dist和空闲8046，浏览器由测试正常启动；原来源或清理失败须保留结果，不借重跑覆盖失败。

## 最终检查

- [x] 默认测试明确跳过；纯测试与相关回归、Ruff／格式、浏览器严格TS及收集检查。
- [x] 独立新库正常来源、69次真实GET、四项目40文档的最终原始结果。
- [x] 实际缓存与时延统计、八张代表图检查、完整数据库读取不变。
- [x] 最终自有进程／端口／库／会话清理与日常六锚独立核验。

本机原生环境不是4核／8GB／SSD的完整50／10／10参考负载。最近五年交互、数据就绪后日批五分钟、异常可见性五分钟、多日运行及T19总体继续分别验收；本轮不部署、不升级或重启日常0033，也不扩研究／模拟许可。
