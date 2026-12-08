# 真实股票机会接入验收（2026-12-08）

本记录汇总真实数据、独立 TEST、正式本机切换及公开页面结果。GitHub Pages 静态部署及字节核验、**13:03自然采样的七标的有效行情及完整公网四宽浏览器链已分别通过**。午间原HTTP响应与下午已保存行情分别保留，不把午间200、闭合夹具或未留存的下午原raw冒作更强证据。

## 范围与当前状态

| 项目 | 当前结论 |
| --- | --- |
| 真实股票池、上市资料、已完成日线、日线风险状态 | 已取得并重开原件：上证50的50只股票、每只61根日线 |
| 确定性初筛、原始记录及公开只读 API | 50只可计算、18只通过原规则、按原排序截取5只；本机及真实公网 GET 已实收5只 |
| 第四次全新 owned TEST 正常切换链 | 已实际退出0并重开原件；前三次 unknown 独立保留 |
| 正式本机同库受控切换 | 已实际退出0；旧9进程正常退出并关闭原句柄，原任务精确退役，新任务自然启动 |
| 来源配额历史、300秒冷却 | 已保原完整前缀；新 activation 的原 `not_before` 不变 |
| Pages 发布 | commit `345b0d1bfea99250792a49ffa68734f21a449859` 已 built，五项静态文件实际字节与已测构建一致 |
| 下午七标的有效行情及完整公网四宽 | 已通过：13:03自然采样，本机/公网7条有效快照；四宽48份实际正文、收藏reload和原浏览器关闭 |

页面供所有访客免登录读取同一份公开资料，本机仍是唯一行情采集端；网页读取周期60秒，行情采样周期300秒。公开路径不包含账户、凭据、命令写入口或任意 URL 代理。本次没有改变 Funnel 配置，也没有把数据库端口公开。

## 真实数据与原始筛选

来源为 `baostock-stock-opportunities-v1`，锁定 BaoStock 0.9.4。2026-12-08T03:57:22.617185Z 至03:59:45.686854Z，单个独立匿名 SDK 会话顺序完成103次查询，全部返回成功，耗时143.069669秒。实际取得：

- `query_sz50_stocks(date=2026-12-07)` 返回的50只成分证券；范围明确为上证50，不是全 A 股或全市场成交额排名。
- 每只证券的真实代码、名称、类型、上市状态、上市日期，以及最近61个真实交易日的不复权收盘价和人民币成交额。
- 真实交易日历；日线 `tradestatus` 与该日证券列表交易状态相符，`isST` 有明确来源值。本批截至2026-12-07的50只均为非ST、正常交易。

原规则 `trend-pullback/v1` 的覆盖分区为：`universe_count=50`、`evaluated_count=50`、`eligible_count=18`、`insufficient_count=0`、`excluded_count=32`。排除32只中，21只趋势条件不符、11只风险阈值不符。最终五只为农业银行601288、工商银行601398、中国银行601988、中国建筑601668、长江电力600900。

这是技术条件筛选和排序，不是校准胜率、仓位分配或买入承诺。18只通过日线规则不等于18个当前买点；五只入选也不表示已有当前入场资格。入场/失效状态仍须用已存五分钟报价及原180秒期限独立判定。

正式初次分析记录：

| 字段 | 原值 |
| --- | --- |
| `analysis.id` | `b7b312eedf97ea1fe5e52ae7b89487070e0f6ea36718318eca677c0ebf36cc97` |
| `as_of` | `2026-12-07` |
| `created_at` | `2026-12-08T04:02:12.161430Z` |
| `valid_until` | `2026-12-08T07:00:00Z`（北京时间15:00） |
| `input_hash` | `1227bb4f8dadcf4efadbf8369dbaf95495104771a611fe8e07398c1b8c45fecb` |
| 初次 `universe_version` | `2026-12-07`，保留原导入值，不后改为新版格式 |

官方成分信息按周更新。初版曾错误要求成员 `updateDate == as_of`；独立真实查询2026-12-04实际返回成员日期2026-11-30，已据此修正。最终适配器使用同批真实成员日期，最多接受14日旧快照，版本为 `members-<实际成员日期>`；日线及风险日保持实际 `as_of`。旧初次输入、原哈希和初次分析不重写，新旧版本可并存。

首个全量基本资料请求触及既定5秒套接字预算，SDK返回10002007，无可导入快照；该失败保留。随后仅改为池内逐代码查询，未增加5秒套接字、30秒单查询、180秒总收集及185秒父边界。真实成功 raw 的 SHA256 为 `e4631fe6502a382c1d59e73d223b32a0d6473c0c9e6ba631cc6d001f24eaf176`。

来源原件与详细时钟、用途边界见 [BaoStock接入说明](opportunities-baostock-source-20261208.md)。其中原始实际收集、未注册纯计算预览和后续独立正式导入分别保留，不能把预览冒作注册或公开许可。

## 第四次独立 TEST

唯一通过的 owned TEST 为 `.local/opportunities-owned-test-20261208/35b2e54cd687413a8d6cfcd1675533cc/`，独立 TEST root 为 `af71bcae6f0349018a828b45c2b0bb4d`。原工具54335/chunk `0f17c1` 实际退出0；父、原 worker launcher、原 interpreter 均实际退出0，原句柄关闭。

此链核对同一0052数据库的旧配置正常停止、新 v4 opportunities 配置准备与启动、真实 TCP 的主API/公开只读桥、正常停止及 stopped probe。17份实际响应正文共4743字节已重开；主链14个及桥2个原进程观察均退出0并关闭句柄。79表仅 `intraday_runtime` 改变，其余78表和15序列保持原样；两次来源 activation 都保留300秒门禁，实际来源尝试为0，未注入报价或金融数据。

因此它证明空资料条件下的配置、生命周期、路由及边界，**不证明真实来源成功、非空规则恢复、OS重启、Task重试或多日稳定**。独立真实50股收集与正式采样必须使用各自原件，不混用这条 TEST 的覆盖。

| 原件 | SHA256 |
| --- | --- |
| `result.json` | `64e076a5437582f6d5e1a31f7fbcbe1751db8de969b80921db600965afe8d88b` |
| `parent-result.json` | `1ab207a509224e9e57077698251b2e2158f4282fac2eabd733b9c7400748d210` |
| `reopened-audit.json` | `71c29d9931e329e33c3f2c8dfb33a3343f0b8328c2b71310a795934e53623f0c` |

前三次 `e4f82…`、`9518…`、`f6a4…` 均保持 unknown；各自正常或独立收尾不改原失败。已知问题包括 TEST机会目录未先创建私有ACL，以及 TEST venv 的 base-python alias/junction 不符合原桥文件准入。第四次仅修 TEST准备过程，未为通过而放宽生产安全校验。生产 D 解释器和原桥九项依赖已另行只读准入，未修改 D 环境。

生产门禁重开唯一通过 TEST 的 contract、同 case 计划/root、三个原脚本哈希、原父子100ns身份链、退出/关闭原件及 stdout/stderr 原字节，不能只信 `status`。该门禁48项纯回归通过，冻结于生产编排目录的 `owned-test-gate-peer-freeze.json`。

## 正式本机切换与历史保护

生产编排目录为 `.local/opportunities-production-rollout-20261208/683ee7aedeff40f5baa9c928fad9ae38/`，本次输出子目录为 `0c4b044988a8421bbad3c0e09876d76b/`。父收集目录为 `launches/6b24c199f21f43dc9eb90c3b6de118d4/`。主结果为 `local_cutover_verified_external_https_pending`；原 Popen、launcher Native、runner Native 均退出0，句柄关闭，编排五脚本前后哈希一致。

- 原 supervisor/launcher、host/launcher、PG、relay launcher/server 共7个进程先按原票据正常退出0并关闭句柄；原 watchdog 精确退役。旧桥2个进程随后按原票据退出0、关闭句柄并退役原任务。
- 完成上述退出后才复制批准文件，后续新 revision 操作全部使用 fresh worker，不由长期父进程重载旧 Python 模块。新 watchdog 和新桥任务通过显式 resume 后自然启动，没有调用 `Task.Run`。
- 继续使用正式 root `96b19e2b12a8405d8343b17081e07a40` 的同一0052数据库，未运行迁移、未复用旧unknown锁、未修改业务历史。原130条行情事实逐项保留，原规则/事件/命令均为0；本轮不能冒称非空规则恢复。
- 正式切换前后79表仅 `intraday_runtime` 变化，15序列不变。推荐资料位于独立 SQLite store，未把日线筛选写入原PG金融事实表。

| 绑定 | 原值 |
| --- | --- |
| 新部署 | `2aa00ce00ad1462388af01585c749ebe` |
| 部署 SHA256 | `8ecb61844e0fa115dbfc45c892e4d463ee7b6629f901205dfb5f1d1bd7f37f08` |
| 后端 source fingerprint | `02af725787d959f41de92b48d6c06a2c51e1b276ef912cc1113059176e3a0500` |
| API instance | `877d1c0f-99b8-43b6-9293-cfa4f1b7324c` |
| 新公开桥 root / run | `3950e513b6964ef7a2a992a728e16c97` / `78ca0ce180d6473bb2635cb28ef57741` |

本机 normal 静态目录是原已验收普通界面的新物理副本，本轮没有把它冒称为新推荐首页；新推荐首页使用独立 Pages 构建。新桥仍绑定本机8064，Funnel既有指向和配置未改变；原本机公开 app 的数据库及来源配置仍为 `None`，没有第二个采集器。

## 来源冷却、午间与下午的独立观测

原来源 journal 完整前缀 SHA256 为 `55ec3791bd0f62e4b80e79fc27a680e4a96b56678ec8f2fdea509ce3bffe3673`。完整 v1/v2 记录及 head 已纯读重放，新 epoch `fe505ee24aff457fac6da9da5e5adbfc` 的 activation 为 sequence572：

- `recorded_at=2026-12-08T04:28:16.321023Z`；
- `not_before=2026-12-08T04:33:16.321023Z`，原300秒门禁没有缩短；
- 冷启动核验时新 epoch 尚无 attempt，原先限制及配额身份没有重建。

根代理随后保存首个自然 sequence573：北京时间12:33:21请求原两标的加五候选，共7只，来源HTTP200。午休观测不构成当前资格；12:33:41的已保存主API正文明确为 `INTRADAY_SOURCE_CLOCK_INVALID`、`quote_status=unavailable`。应保留这一准确原因，不能仅凭HTTP200宣称七标的有效采集，也不能凭该代码单独认定系统时钟再次失准。

`.local/.../api-observation-313241de380d4ccca387b457adc90f6c/` 保存冷却前的实际响应；`api-observation-c47cbaa5b3cd4a2683177615627e68b2/` 保存首轮后的响应，均在上述生产编排目录下。本机和真实公网机会GET实收5只，冻结分析身份保持原值；这与五分钟报价能否用于当前入场条件是两项事实。

13:03周期后，独立只读观察器原工具18389/chunk `825476` 退出0，`saved-watch-fbee0f2812c644fd88eda645b4df528c/32.body` 实收7条当前快照，原SHA为 `d4b7ff60baa62cfeddcfb46602beb48ce3c122123afbe8cbe52037af56ecbfc5`。观察器仅每60秒读取已保存 API，不控制来源。

`api-observation-5fc9090c780f48d4af5b4e84da7a2d2f/` 随后实际保存本机及公网的机会/盯盘四份200正文。七标的均为有效快照；五候选在该时点有4条 `watch` 和1条 `entry_condition_met`。这是原技术入场条件命中，不是历史阈值穿越事件、下单或收益证明；正式规则/事件仍为0。全部五条当前资格沿用原截止 `2026-12-08T05:06:23.823877Z`，快照展示截止为 `05:08:53.823877Z`，读页面没有续时。

原资格自然到期后，`api-observation-b9dbbc14969d43a58b46fb70964bd83e/` 在05:07:11至05:07:13实收另一组本机/公网200正文。公开机会在原 `checked_at=05:07:12.163918Z` 五条均已回到 `waiting_quote`，quote及资格截止均为null；此前命中项也撤回。七条监控快照仍处于独立330秒展示期限内，这不延长180秒入场资格。该观察没有修改系统时钟或触发来源，只证明本次API自然到期撤回，不冒称新生命周期浏览器到期或买卖穿越提醒验收。

relay每代最多保留前4份完整原raw，本代它们发生在午休；下午批次原raw没有留存。后续摘要与实际API的独立核对不得声称已重放同一下午原raw，也不得拿12:33原raw替代13:03的字节。每日18:30自然更新、跨日和多日稳定性仍待独立验证。

独立离线见证 `.local/opportunities-natural-witness-20261208/77d7114874d2452a8780ac50f827a25e/` 的父/Popen/Native均退出0、句柄关闭；完整587条来源历史及13份原件字节重开通过。`witness/witness.json` SHA为 `d28f3968990724a2de0c0a0b15478800dd755e115f73a733bb0c177e06dcdd0b`，状态明确为 `natural_raw_and_later_summary_api_observed`、`saved_api_matches_capture=false`、`later_raw_body_available=false`。原午休见证 `022f6838551d4993bea782d7b61fcabb` 的partial退出4保持，不重标为下午成功。

实际 API 四份原件另经 `comparison-v2.json` 核对：仅各自 `checked_at` 不同，其余本机/公网完整内容相等；五候选的价格、来源和原报价/接收/新鲜/展示截止与盯盘七标的中的对应行逐项一致。跨两种DTO的时钟按精确UTC瞬时比较，原 `Z` / `+00:00` 字节保留。首次附加检查错误地直接比较两种合法字符串拼写而失败，没有生成成功收据；后续比较未修改接口或原件。

## Pages 已完成的有限证据

[公开页面](https://yangmingsjtu.github.io/laicai/) 的发布记录位于 `.local/public-pages/3be7d16d7f5441859b45a4638658ce52/publication.json`。原发布记录状态仍为 `pages_configured_deployment_pending`，不改旧回执；后续独立 `verification-5f79e4ed5a52446b829faf5735c13c3e/result.json` 已取得 GitHub `built` 状态，并实读校验以下五项与已测构建逐字一致：`.nojekyll`、`index.html`、`public-monitor-config.json`、JS、CSS。

该后验结果为 `github_build_and_published_bytes_verified`，它与随后浏览器交互链分别保留。真实公网 verifier 另补完整冻结 analysis 与11个固定候选字段的跨读取/历史一致性，以及实际观察时的分析和状态截止；动态 quote/state 不当作不可变字段。

## 实际公网四宽验收

原工具34219/chunk `6f1a45` 退出0，`artifacts/opportunities-public-live-20261208-c4de93f7/proof.json` 为 `verified`。实际运行05:03:54.676Z至05:04:26.998Z，覆盖1440/1024/768/390四宽，共48份实际正文。四宽均检查同一真实分析/五候选及完整固定条件、七条原期限内的新鲜报价、历史详情、本地收藏在真正文档reload后保留、无自动Ollama调用与无横向溢出。实际 `browser.close()` 完成，关闭后连接为false，页面/正文/请求错误均为空。

该浏览器沿正常网络出口访问真实Pages和Funnel，实际peer可以是本机代理，不声称固定公网IP直连。没有路由夹具、模拟API、额外行情来源请求、账户登录、真实下单或自动AI推理。

最后验收器SHA为 `2ca597c5a2531b192313a08be6b7c0aebab4ff08ac1665bc81aca4ab553e20bc`，27项纯测试通过；显式snapshot模式必须七条全部新鲜，六条新鲜加一条过期的合法混合DTO被拒。此为部署后只读验收工具收紧，原63文件部署清单及原版本不重标。先前两宽午休视觉验收 `opportunities-public-visual-20261208-b490cc59` 和其首个脚本unknown独立保留。

独立 `independent-audit-product-surface.json`（SHA `2a1a2cb306541ba554a05db7a79c5f873eb6692d4dfafa71b4696a0dac6c5f3e`）重开48份正文：28静态、12机会、4历史、4监控，实际长度/SHA/200/CORS及原期限均通过；4次文档reload具有新的timeOrigin与文档请求。原owner工具终态0与Playwright正常close分别记录，不冒称额外Native退出证明。1440/390截图已经目视检查，四宽未包含320。

## 本轮检查范围

专项验证分别保留原结果，不相加为全项目测试数：后端机会/运行时/来源95项、前端66项、relay237项（1项旧真实重放未启用）、部署相关223项、桥69项、生产门禁48项、自然见证17项、最终公网验收器27项。TypeScript、相关ESLint/Ruff及生产构建通过；独立闭合四宽88正文只是先行工程验证，实际非空公开链使用上述48正文。最后仅同步文档和离线验收工具，后端source fingerprint保持 `02af725787d959f41de92b48d6c06a2c51e1b276ef912cc1113059176e3a0500`。

## 保留的能力边界

- 证券池限定为实际上证50，日线及 ST/停牌状态仅截至已完成交易日，不包含盘中新公告或所有公司风险。
- 来源匿名可连接、用户明确选择公开页面及本地用途记录，都不等于取得供应方新增书面传播许可。原用途依据、未核实部分和来源原件须继续保留，不继承旧ETF研究或单只股票展示权限。
- 本次不证明投资收益、校准胜率、自动交易、非空真实买卖穿越、非空规则恢复、OS重启、Task异常恢复、多日稳定或全天持续可用。
- 第一批失败和独立收尾、第四 TEST 通过、正式切换、Pages字节核验及后续下午/浏览器验收，必须分别保留原件和真实终态，不用后来成功重标旧unknown。
