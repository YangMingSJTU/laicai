# 市场主策略显式切换工程验收

## 结论与范围

2026-10-19完成MKT-05的当前单品种工程单元。市场主卡显式选择固定MA或精确注册发布，核心判断、仓位、指标及输入/生成/有效时点常显；完整说明、来源、指纹和历史在同页展开。策略观察与所选账户、固定收益报告及区间独立，只有查看原策略的入口跳转。

本次无新迁移、依赖或冻结金融源码变更，代码结构头仍为0031。未打开、升级或改写原0028保留/日常库，未启动监听API、Worker或外部数据来源。有限TEST测试不是真实行情、持续正式观察、收益承诺或真实模拟许可，T12/T19总项保持未完成。

## 实现取舍

比较前端筛选既有最多100条版本列表与市场专用只读投影，采用后者：稍增分页校验，但完整目录可达，也避免复用会锁发布行的观察读取。三个GET在独立结构预检后，使用单个RR/READ ONLY快照、普通SELECT，不触发业务写入。

目录固定完整成员；历史固定读取时点、水位与成员指纹。新增高号不混旧页，候选集合或旧前缀改变则409；不只依赖MAX序号。摘要先取精确发布的原始最新候选再核验，不预过滤坏绑定后退到旧的好记录。合同见[市场策略读取](market-strategy-selection.md)。

当前有效需正式、valid、该发布最低样本数、当前调度修订、未过期，并核验前后端研究能力、运行意图/实际状态、登记及新鲜心跳。初始化、样本不足、暂停、旧修订与仅行情均明确标识；检查证据最长保鲜三分钟。最新不足不被更早valid替代，缺失不变成中性或零仓位。

## 最终实际验证

| 验证 | 结果 | 证据 |
| --- | --- | --- |
| 后端全部非integration | 7,538通过；1,231排除；56.66秒 | [JUnit](../artifacts/market-strategy-selection-backend-final-v2-20261019.xml) |
| 新后端专项与相关回归 | 118新专项、组合386通过，已包含上述全量 | [JUnit](../artifacts/market-strategies-backend-unit-v2-20261019.xml) |
| 新自有PostgreSQL及进程内HTTP | 4通过；33.69秒 | [JUnit](../artifacts/market-strategy-selection-owned-pg-final-v2-20261019.xml) |
| 前端全部 | 87文件、3,301通过、无跳过；30.70秒 | [JUnit](../artifacts/market-strategy-selection-frontend-final-v3-20261019.xml) |
| 新离线浏览器 | 7通过；8.5秒，含三视口 | [JUnit](../artifacts/market-strategy-selection-offline-final-20261019.xml) |
| 浏览器回归 | 13监测双轴＋8来源历史通过 | [监测](../artifacts/market-strategy-selection-monitor-regression-final-20261019.xml)、[来源](../artifacts/market-strategy-selection-task-regression-final-20261019.xml) |

前端全量包含开启`LAICAI_MARKET_STRATEGY_CROSSSTACK=1`后的实际DTO解析：后端最终PG报告内5份目录、9份摘要、6份历史，共20份成功公开响应，由生产前端解析器按原查询重新核验；历史使用同一精确发布的真实摘要。不是把独立前后端夹具互相当成接口实证。此项默认不启用，缺报告不假通过。

Ruff、471个Python文件格式、ESLint、Prettier及生产构建通过。最终入口`index-biVM-JnQ.js`904.78kB、gzip257.56kB，超过500kB警告仍在；本模块不声称包体或性能验收通过。两项框架弃用警告保留。

## PostgreSQL边界与业务隔离

仅经双显式隔离开关、私有逻辑admin目标和已审查所有权工具，正常创建、迁移随机TEST库。所有库均按精确名称/OID/owner/marker核对后正常清理，不强制断开连接。无main lifespan、监听服务或Worker。

1. 正常草稿、验证、发布、启用与注册任务执行产生双均线正式、价格动量初始化及不足样本记录。发布第二版本不改旧事实；固定MA的回填/修订不冒充注册观察。另验仅行情与过期。
2. 正常创建23个发布及23份观察，目录和历史均跨页可达。新高号不进入旧历史；新增成员/归档使目录失效，归档精确读取必须明确允许。
3. 不同草稿的正常发布保持未提交，先读取目录，再提交并复读，旧context返回409；另一个新库同TEST品种不能借用原context。未通过触发器旁路或伪造序号制造普通写者并发。
4. 在新库正常准备非空账户链，保留8点固定比较、NAV 1.0324。切换两个策略的GET前后，账户、配对、报告、金融修订与整库指纹一致。

每个目标GET实际核验只读RR、无DML/FOR UPDATE/FOR SHARE/advisory lock，前后全库指纹一致。健康预检单独允许结构SELECT。响应和受控失败均no-store；公开采样拒绝实际库名、私密标记、DSN及任务凭据，不阻止合法公开来源链接或分页context。

## 页面、导航与问题修复

新浏览器读取生产dist，所有资源和API均由封闭路由夹具提供，无监听服务器或网络回退。覆盖首20项外的策略选择、历史追加与原地证据、刷新/Back/Forward、原策略详情及返回。固定账户A/报告/区间不随所选观察B变化；403、404、坏200撤回观察后，503不能复活旧内容，账户报告不受影响。

新前端边界补齐非偏多却持有风险权重、无效年份UTC时间、非URL-safe分页令牌、valid低于精确发布最小样本等反例。样本数修复先复现摘要/历史失败，前后端均新增回归；insufficient仍允许较少样本并保持空方向/权重。仅行情已有记录需显式只读展开，不能因旧缓存重显为当前研究。

初始两项App断言遗漏新增独立URL字段，跨栈测试误用被测试环境改写的import.meta文件URL，浏览器测试将“显式返回按钮”误当浏览器Back；分别修正精确预期、明确文件路径与操作顺序，未放宽生产校验。对应失败JUnit保留，最终结果以上表命名报告为准。

1440×900、1024×768、390×844各生成核心、历史及独立实验三图。root实际查看3图，独立复核查看其余6图，样本均为21、长指纹自然换行，无横向溢出、按钮遮挡或账户串用。9图按字节哈希核对后保存：

- 桌面：[核心](assets/market-strategy-selection-20261019-1440-core.png)、[历史](assets/market-strategy-selection-20261019-1440-history.png)、[实验](assets/market-strategy-selection-20261019-1440-experiment.png)。
- 中屏：[核心](assets/market-strategy-selection-20261019-1024-core.png)、[历史](assets/market-strategy-selection-20261019-1024-history.png)、[实验](assets/market-strategy-selection-20261019-1024-experiment.png)。
- 手机：[核心](assets/market-strategy-selection-20261019-390-core.png)、[历史](assets/market-strategy-selection-20261019-390-history.png)、[实验](assets/market-strategy-selection-20261019-390-experiment.png)。

## 尚未完成

本机复查仍仅PostgreSQL监听15432，8000/8037/5173无常驻应用。原库切换和唯一持续研究Worker、完整确认/金融/安全来源生命周期、真实个股资料及完整PRD仍待验。自用项目不保留旧版运行兼容；升级前一次备份用于保护想保留的数据，不是长期双版本方案。本轮没有把用户关于备份的提问当成升级或重建原库的许可。
