# 股票分红依据资料链验收

状态：本资料链有限验收通过；后端非集成22877通过／5条件跳过，前端7669通过／26条件跳过。不代表完整T24。

## 能力与边界

按[模块方案](stock-cash-evidence-plan-20261024.md)采用独立0045快照／收据，不扩旧七来源合同。固定四份官方PDF保留实际原字节、SHA、大小、选定文本和原收取串；语义摘要不含时钟，收据绑定完整批次。中期报告确认与两份公告／修订条款分开，年度实际实施、个人支付、完整事件／单位覆盖及股票TTM仍未知。

默认关闭的有限CLI不加入Worker，来源读取在DB会话之外。正常GET为RR／READ ONLY，不采集、不排队；同页常显金额、日期和实施状态，修订、四原件及双锚原地展开。fresh资料未连接不阻挡独立依据；撤权、晚响应和Activity保留各自边界。新当前结构为69表／106正常保护／13序列，历史0044及更早实证不改标。

## 离线回归与发现

- [最终核心143项](../artifacts/stock-cash-evidence-core-envelope-final-20261024.xml)通过，原会话9784退出0；包含合同、CLI、路由、存储和迁移，非真实来源／PG证明。公共模型副本藏字段的2项红测、四来源顺序及4MiB总量的4项红测分别保留；修复不放宽单件、时钟或摘要要求。14种原未知结果与次级清理失败组合保持同一原异常，不泄漏私值或声称回滚。
- [来源离线575项](../artifacts/moutai-cash-evidence-source-offline-final-20261024.xml)通过，包含新89项与既有纯解析器，范围重叠不相加。原50／55秒、专用4／4／3／143页和四PDF合计4MiB不变；父重验原件与文本，不宣称独立PDF解码。
- [前端最终7669项](../artifacts/stock-cash-evidence-frontend-complete-20261024.xml)通过、26项条件跳过，原26222退出0、249.10秒。此前22584的9失败／7647通过、84332的1失败／7659通过均保留原JUnit。原模块断言隔离新增独立GET，新增真实组合测试单列；设置正向fixture更新到0045，不取消旧头负控。fresh `not_connected` 隐藏新资料有独立红绿；未提高默认worker数、断言预算或超时。
- [验收工具纯151项](../artifacts/stock-cash-evidence-chain-pure-final-20261024.xml)通过、5项真实资源条件跳过。真实owned context负控发现class属性不能触发保库，已改实例code；清理前先保存并重开candidate，再在lease内重验。浏览器停机重验必须有实际document、JS及API正文；Node保存原毫秒串，仅跨Python／Node采样用固定31.25ms测试量化界，不是生产期限或SLA。
- 当前头机械适配的[4061项](../artifacts/schema45-mechanical-pure-final-20261024.xml)通过／3平台跳过／1集成未选中，范围与最终全量重叠。只更新当前fresh schema／保护／表清单及正常备份边界；旧迁移、冻结金融清单、历史验收不重写。

## 首轮正常入口失败

[父回执](../artifacts/stock-cash-evidence-pg-cluster-455f31752b2643e2b556d5b6b412abba/receipt.json)与[案例回执](../artifacts/stock-cash-evidence-pg-baf3cf3504bc4646bdc9964aefd778ea/receipt.json)保留 `unknown`。原root会话48901退出1；五项实际测试中四存储PG通过并清理，各自身份保留，正常来源／页面案例失败。原CLI48716退出1、stderr为空、stdout仅封闭unconfirmed；尚无四PDF、HTTP或浏览器证据，不归因远端失败。

验收启动器以base Python `-I -S`插入包路径，未初始化真实venv；下一层正常来源子进程按sysconfig取到了base包目录。[无IO对照](../artifacts/stock-cash-evidence-cli-environment-green-second-20261024.xml)复现旧包目录下的子导入ImportError，并验证标准site按真实pyvenv.cfg初始化后，与正常venv的七项路径一致，下一层独立子导入成功。未用探针替代实际采集，也不反推未保存的首CLI异常细节。仅修验收启动器，不改生产采集器；[最终153项工具回归](../artifacts/stock-cash-evidence-chain-bootstrap-pure-terminal-20261024.xml)通过／5真实资源条件跳过，原94164退出0。

随后[独立停机补件](../artifacts/stock-cash-evidence-pg-cluster-455f31752b2643e2b556d5b6b412abba/post-audit-stop.json)按实际进程出生时间、精确参数、用户／目录所有者、实例system identifier及五个TEST库身份核对。四个已清理库名／OID均不存在，唯一保留库23099保持，管理员连接只读且无其他会话。只用smart正常停止：pg_ctl40308原句柄及PG43844后续新持有句柄均退出0；不冒称旧父句柄终态。原unknown回执哈希不变，未DROP保留库或删除数据／凭据，也未启动API、Worker或采集。

## 第二轮全新实例正常链

原root会话63213退出0；[父回执](../artifacts/stock-cash-evidence-pg-cluster-34cbb74d6f104b368a6a5edb8e54d4a3/receipt.json)及[案例回执](../artifacts/stock-cash-evidence-pg-5de752b9b176428e85a62ffaab7d2094/receipt.json)均通过。[原JUnit](../artifacts/stock-cash-evidence-pg-cluster-34cbb74d6f104b368a6a5edb8e54d4a3/junit.xml)精确五项通过：四存储PG与一个正常实采／TCP／四宽页面案例，不把四浏览器项目重复计成五项PG。父总62.047秒，原300／共享220秒预算未变；后者覆盖四个前置存储用例，不从主案例重置。

新PostgreSQL17.11实例system identifier为7700051100671805812，正常迁移0045，69表／106正常保护／13序列。正常CLI10300原生进程退出0，四PDF合计1,452,896字节；开始2026-10-24T02:11:13.194599+00:00、完成02:11:14.226586+00:00，原收取串各自保留，数据库登记另为02:11:14.499712+00:00。来源未保存HTTP响应头，不宣称四原始header证据。只两张新来源表由0变1；目录、旧资料／日线、金融事实与许可未预填，fresh `not_connected` 页面仍能展示依据。

正常 `create_app` 在同进程Uvicorn线程独占8044，非TestClient也不是独立API子进程。实际只读GET与四宽构建页面沿同一双锚，核心两条金额／日期／状态常显，修订与四份来源本页展开；每宽首次读取与按钮重读各一次，展开不采集、不另跳详情页。实际clientWidth为1440／1024／390／320，不称305或经典滚动条验收。

独立停机后重开核验73份实际body：浏览器72份（52 API、20 document／assets）加直接GET1份，目标资料GET共9份；未收取正文的非成功header-only为0。29项构建资源与1732项源码initial／final／当前一致。12张实际PNG由主、辅代理各逐张检查，无横溢、重叠或金额裁切；截图只覆盖视口，320来源图第四份hash在下方自然滚动区，不能说该图全部入镜。完整正文及横向文字几何另由实际DTO与浏览器断言验证。

API正常lifespan、线程、socket、应用engine／session与案例engine分别关闭，浏览器原runner0及后代结束均确认。新五库名／OID独立确认不存在，三个系统库保持；原pytest12000、PG44952及pg_ctl34236均退出0。仅清理本轮自建TEST库及成功实例临时凭据，数据目录和原件保留；首轮保留库不动。停机后附加计数曾漏解URL编码而误拒，按原合同解码后只读重验通过，未改原件或重跑实际链。

## 独立PDF重提取与视觉

[新进程重提取](../artifacts/stock-cash-evidence-pg-5de752b9b176428e85a62ffaab7d2094/pdf-replay.json)原工具退出0：实际PID7772、0.719秒，20秒绝对watchdog，只有本机原件读取，无网络／DB。从保存PDF重提取全部选定文本，逐字匹配，重新装配后语义摘要与完整收据均一致，并与实际HTTP投影相同。使用同一生产解码器的新进程，不称独立解码算法；未更新原收取时钟。

Poppler110dpi渲染4／4／3／143页文档中的1–4／1–4／1–3／1、32、33共14页，主代理逐张核对标题、单位、条款、修订舍入和报告确认；不是对143页年报逐页审读。[视觉清单](../artifacts/stock-cash-evidence-pg-5de752b9b176428e85a62ffaab7d2094/visual-review.json)保存全部26张新图的实际摘要及证据限制。PDF字节校验与人工视觉、浏览器DOM几何分别记录，互不替代。

## 剩余边界

完整覆盖、年度实际实施、支付到账、单位转换全集、股票TTM及自动计划独立待验；本次不开Worker／monitor／auth，不变更金融许可、日常0033或部署，不完成T18／T19／T24总项。

## 最终回归与收尾

[非integration后端全量](../artifacts/stock-cash-evidence-backend-full-20261024.xml)原会话28348退出0：22877通过、5条件跳过、1472未选中，控制台625.61秒、JUnit623.462秒。跳过为3项Unix权限及2项显式真实目录进程；未选中不计通过。两条既有依赖弃用提示与新增原生import探针的xunit2 `record_property`提示均保留，不隐藏或据此改超时。前端原26222退出0、7669通过／26跳过，249.10秒为runner墙钟，JUnit各并行suite耗时之和不是该墙钟。

按精确testcase身份核对：核心143、来源575、工具组合中的106个后端项及机械组合3490个后端项均包含于最终后端全量。工具组合其余47项、机械组合其余571项属于各自独立范围，且组合彼此可能重叠，均不累加为新通过数。三次前端全量、负控红测与实际入口首次unknown分别保留，不用后续绿测改标。

最终构建原3499、ESLint原74038、Ruff全量及974份Python格式检查通过；原有大chunk构建警告仍在。Markdown、`git status --short`与 `git diff --check`核验及各原件摘要见[最终检查](../artifacts/stock-cash-evidence-final-checks-20261024.json)。未提交／推送代码，未改变日常服务或保留库。
