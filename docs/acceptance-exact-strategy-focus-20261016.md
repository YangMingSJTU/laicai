# 精确策略详情与上下文导航验收

日期：2026-10-16。结论：当前代码的精确发布、固定MA原上下文详情与入口接线通过有限工程验收。无迁移、依赖或冻结金融源码变更，代码头0029；原0028库及日常进程未切换。

## 产品缺口与选择

按PRD 5.1、STR-04及AC-01核对：原账户生成`?page=strategies&release=...`，App却不消费，可能打开最新无关草稿；市场固定MA入口也无参数。固定MA实现标识不是注册发布UUID，不能硬接或按同品种最近账户猜测。

比较定位可编辑草稿/版本列表与现有策略入口的精确只读焦点，采用后者：无需新导航、迁移或来源接入，旧/归档发布不受新草稿覆盖。代价是详情与编辑分开，明确提供原入口返回及工作区入口，不在只读组件挂no-op写按钮。

| 入口 | 精确目标 | 展示与边界 |
| --- | --- | --- |
| 账户、已发布版本 | 唯一release、scope、instrument。 | 名称、版本、算法、品种、原发布时间、归档常显；完整配置/预测目标/指纹原页展开，不提供保存/发布/启停。 |
| 市场固定MA | ma-5-20、品种、模式、原market_context。 | 原判断/日期/MA/实际生成时点常显；原快照、任务及哈希展开，不读注册发布或最新观察替代。 |
| 无行情上下文的规则 | 明确品种/模式，context缺省。 | 仅固定规则，观察/上下文为null，不补中性、均线或生成时间，不调用数据库。 |

发布读取核对原ID、单一品种/范围、版本关系、规范哈希及配置边界；合法Decimal科学计数等封存形式保留，不改写封存值。这里只核对公开引用与配置关系，不重算配置哈希、策略输出或账户收益，不将当前调度元数据解释为原账户在线。

固定规则接口收敛为单一`fixed-market-strategy/v1`合同，旧无参latest行为取消，不保留双合同兜底。有context使用实际数据库身份及RR只读事务，核验精确视图、当前研究停用权限、原观察输入的品种/模式/版本/哈希字段关系；不重演完整输入数学。真实范围仅当前ETF；fixture上下文必须规范TEST品种和实际测试库。静态规则的fixture标记不代表读取/计算了合成数据，也不据此宣称库隔离通过。

重复、不完整、混预测/市场/发布参数、坏上下文或模式不匹配直接拒绝；演示模式遇真实链接不自动切换或读取真实详情。失败撤下旧详情，取消后迟到响应不复活。`strategy_from`保存实际返回入口，不能因为市场URL潜伏旧account就回错模拟盘。精确目标从顶部打开；返回保留原品种/账户/归档/列表及滚动偏好。未保存输入或提交中，“查看此版本”是真实禁用且无href，不能用aria-only假禁用。

## 实际回归

| 范围 | 结果与证据 |
| --- | --- |
| 相关纯后端/API | [318通过](../artifacts/exact-strategy-focus-backend-20261016.xml)，6.12秒，0跳过/1集成排除；包含固定规则、快照、注册算法、身份/发布视图，不是全后端总数。 |
| 全量前端 | [2,708通过 / 71文件](../artifacts/exact-strategy-focus-frontend-bounded-final-20261016.xml)，冻结后maxWorkers=4；JUnit时间为并行用例累计，未记录精确CLI墙钟。 |
| 新自有实际PG/HTTP | [1通过](../artifacts/exact-strategy-focus-postgres-final-20261016.xml)，3.27秒，0跳过；正常迁移新库，不升级保留源。 |
| 专用浏览器 | [最终18通过](../artifacts/exact-strategy-focus-browser-20261016.xml)，32.86秒；三视口、旧发布/旧MA、返回/刷新/浏览器前后、非法参数、模式隔离及读取拒绝。 |
| 旧模块浏览器 | [96通过](../artifacts/exact-strategy-regression-browser-20261016.xml)，168.27秒；提醒/图表/历史/时间线/后续检查/采样12套。业务请求模拟，只有旧历史套件允许精确合成ACK，其余严格GET，无真实API或数据库访问。 |

真实产品红测已保留：原发布参数被忽略[1失败](../artifacts/exact-strategy-navigation-red-20261016.xml)，潜伏account返错页[2失败](../artifacts/exact-strategy-return-origin-red-20261016.xml)，未保存时新链接仍能离开[1失败](../artifacts/exact-strategy-dirty-link-red-20261016.xml)，新焦点继承旧滚动[1失败](../artifacts/exact-strategy-scroll-origin-red-20261016.xml)。修复后[集成157通过](../artifacts/exact-strategy-navigation-final-20261016.xml)，另有69链接/固定规则及56发布详情新增回归，均纳入全量。

首轮默认并发前端执行时仍有并发编辑，2,707项中1项既有自选测试5秒超时；单文件7项复验通过。冻结后控制并发完整通过，不增超时、不删断言，不将首轮写成通过，也不据此断言已消除所有偶发时序问题。首次新组件缺失造成的收集错误不充当产品红测；发布Decimal边界另有定向先失败后通过。

## 实际数据库边界

新随机TEST库正常迁移，先经原pipeline保存30条合成输入的正式MA观察，再正常新增31条输入的下一观察；经原策略服务创建/校验/发布/归档A，再保存较新的无关草稿B。实际GET仍精确返回原8月30日判断、MA5=128/MA20=120.5及归档A的原配置哈希，不借新判断或B。空context返回静态规则；错模式和不存在发布明确拒绝。

固定MA GET的实际SQL验证RR/READ ONLY、无写/业务锁；发布GET验证全SELECT/无锁及全库保持，**不声称原发布接口也使用RR只读事务**。全部读取前后新库内容/结构/序列指纹保持，原0028保留源前后全指纹一致。首轮SQL守卫误把健康检查to_regclass元数据视为业务表，修正为FROM匹配后通过；这是验收工具错误，不是产品红测修复。

仅root运行有限TestClient和正常迁移子命令，无API监听、Worker、provider联网、金融账户创建、四金融导出或恢复重跑。清理限已验证名字/OID/owner/comment的自建数据库，原库未改。

## 页面与构建

首轮12张摘要/详情图与末轮3张发布追溯补图均已逐张实际查看，核心内容、原页展开及完整长指纹无横溢/重叠或sticky标题遮挡。原发布details取景止于上半配置，下方指纹由独立补图验证；固定MA详情是实际下滚切片，不声称所有内容同时位于首屏。两轮产品源码未再修改，末轮重跑全部18项并生成15图。

| 视口 | 发布摘要 / 配置 | 固定MA摘要 / 依据 |
| --- | --- | --- |
| 1440 | [摘要](assets/exact-release-1440-summary.png) / [配置](assets/exact-release-1440-details.png) | [摘要](assets/exact-market-rule-1440-summary.png) / [依据](assets/exact-market-rule-1440-details.png) |
| 1024 | [摘要](assets/exact-release-1024-summary.png) / [配置](assets/exact-release-1024-details.png) | [摘要](assets/exact-market-rule-1024-summary.png) / [依据](assets/exact-market-rule-1024-details.png) |
| 390 | [摘要](assets/exact-release-390-summary.png) / [配置](assets/exact-release-390-details.png) | [摘要](assets/exact-market-rule-390-summary.png) / [依据](assets/exact-market-rule-390-details.png) |

发布追溯：[1440](assets/exact-release-1440-identifiers.png)、[1024](assets/exact-release-1024-identifiers.png)、[390](assets/exact-release-390-identifiers.png)。

TypeScript构建、ESLint、src Prettier及4个相关后端文件Ruff/格式通过。最终主包804.42kB（gzip227.99kB），500kB提示仍在，不是性能验收。JS `index-CLCH_jCK.js` SHA-256：`afa0f42e1fdda6af2c7854c72582fa44183d672094da79dec413466b609ef89d`；CSS `index-lP16l9zO.css`：`f19faa8b018e01f899bafd51be952046f2eaabf6075cc6f8d736e17ce571f70a`。既有第三方弃用/颜色环境提示未通过升级依赖消除。

## 运行与下一项

只读实查5173仍原PID31484并HTTP200，8000/8037/PG仍原回环监听进程；未重启或绕过执行限制。实际8000固定规则GET仍含旧latest_observation且无新contract，Worker进程0；新前端拒绝其旧响应，不显示替代详情，工程通过不等于日常页面已装载。

下一单元是MKT-06显式所选实验摘要。完整来源变化需补事务级受控记录，安全事件/日志、持续消费者、实际五分钟可见性和T19/30项AC仍待验，见[实施清单](../TODO.md)。
