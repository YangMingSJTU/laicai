# 异常时间线读取优化验收

时间线改为请求内完整验证、仅投影所选页。所有原事件仍逐次重算哈希与语义签名，未显示事件、ACK和跨故障进展锚不跳过；HTTP合同、迁移、金融许可及日常0033不变。实现选择见[方案](incident-timeline-performance-plan-20261024.md)。

## 实现边界

`parse_snapshot`只复用类型校验器，不保存事件或可信结果。原完整读取器和新 `read_timeline_page` 共用 `_admit_stream`；后者完成全前缀验证后，只构造当前页最多20个 `IncidentRow`／`TimelineEntry`。旧完整读取器仍服务当前内部原件核验，不是历史版本运行兼容层。

任意输入的 `build_page` 仍先重验整个列表，模型浅冻结不成为跳过验证的理由。私有装配器再校验所选DTO和固定上下文，不提供外部 `trusted` 参数。仍按原水位读取完整事件前缀，验证成本为线性，不把20条响应称作恒定查询成本。

独立审查发现并修复隐藏序列边界：SQL按持久值筛选后，已有ORM身份对象可能携带本地陈旧／脏序列。现在逐个核验所有分离副本的 `sequence <= watermark`，不能只依赖WHERE或当前页。两个正式负控先证明旧完整分页拒绝、新窗口漏拒，再修复通过。前缀之外的新坏行仍由原SQL条件隔离，不污染旧页。

## 同输入纯Python读取和分配峰值

原输入仅为合法TEST写者生成的合成运维扫描历史，不是实际Worker或来源故障。固定33／101／201事件分别预热2次、测7次，均为 `cursor=None` 的首个20条页面，不是所有页的性能采样；全部原样保存，P95用最近秩法，7样本时即最慢样本。表内中位及P95取wall时长，不是process CPU时间；原wall／CPU样本均保留。准备、JSON摘要检查、cProfile和tracemalloc与普通计时分开。

| 事件数 | 旧完整读取中位 | 最终完整读取中位 | 最终按页入口中位 | 旧／最终按页分配峰值 |
| ------ | -------------: | ---------------: | ---------------: | -------------------: |
| 33     |      266.859ms |         13.669ms |         10.756ms |      420943／340266B |
| 101    |      879.050ms |         34.612ms |         23.777ms |     1108236／418794B |
| 201    |     1841.815ms |         67.188ms |         42.033ms |     2099703／513151B |

201事件的原／最终完整／最终按页P95分别1933.822／102.397／43.152ms。单独剖析实测完整入口构造201个公开记录，窗口20个；原201事件的602次快照解析主要耗在反复创建校验器。旧写者准备173.618秒不计入读取，不用重新生成输入替换原基线。

这些是本机纯Python输入下的测量，分配峰值不是RSS或独立API内存。当前保留全量投影的完整入口峰值为2208773B，未据此声称内存下降；窗口投影减少了全链公开对象。前后实现还包含共享验证重构及水位防线，不把全部差值单独归因于校验器复用。原33事件基线曾短暂并行约2.37秒工具纯测，慢样本未剔除。

- [原基线](../artifacts/incident-timeline-cpu-baseline-final-20261024/receipt.json)：原执行会话57118中的Python终态退出0，基线摘要 `c40c6270164843e68fef81daeeef96f0197afecf23b7b929eecc3d1f102ecedc`。
- [最终完整入口](../artifacts/incident-timeline-cpu-final-complete-20261024/receipt.json)和[最终窗口入口](../artifacts/incident-timeline-cpu-final-window-20261024/receipt.json)：两个串行原Python均退出0；三组输入原文件字节及规范JSON输出摘要逐项等于旧基线，92份当时已加载项目／夹具源码前后一致。
- 最终窗口回执SHA256 `24468722b0763feede141739a59eea9ea36f1d47b98dba133ee1f158f6310484`；最终完整入口 `fe0458c5bd840e59948f5391165992f07a2f9f81628c3641fe4ba928f3c93298`。

## 正确性回归

六类任务／确认／估值／公司行动／比较／决策历史均与原完整读取逐页精确对照。负控包括隐藏头／中／末事件、重新计算哈希后仍违规的长期行动阶段／报告复用／决策进展，以及ACK复制、目标和请求复用；不只验证相邻两条。首／中／尾页仍完整重算所有原哈希，固定head、watermark、核对时点和原15分钟期限保持。

[236项相关回归](../artifacts/incident-timeline-window-all-final-green-20261024.xml)原29743退出0、9.37秒；[51项性能工具纯检查](../artifacts/incident-timeline-profile-pipeline-pure-20261024.xml)另列，不与重叠全量相加。原核心红测35失败／2通过、跨事件60红和隐藏序列2红分别保留；后命名为 `red63` 的报告实际通过，不计为红测。

首次实现候选有两项记录构造顺序断言仍按旧提案编写，已按最终“先全验、再倒序投影”调整，记录数量和精确身份断言保留。另一次236候选采集时，新增测试正把旧oracle的拒绝异常扩为同一503的store或page层，导致两项候选失败；冻结后完整236重跑通过，不把旧失败改标。

最终[后端非integration全量](../artifacts/incident-timeline-backend-full-20261024.xml)原执行会话44580退出0：22523通过、5条件跳过、1467未选中，控制台575.58秒、JUnit suite574.955秒。跳过为3项Unix权限／2项显式真实目录进程；未选中不计通过，两条既有TestClient依赖弃用提示保留。逐项身份核对236／51及上述60中的38个后端检查均包含于全量，剩余22项为独立父脚本纯测试，不累加重叠数量。最初覆盖核对工具把脚本的空classname误归后端，修正为精确源函数分类后核对通过，不影响原测试结果。

Ruff、949份Python格式、七份相关Markdown的Prettier及 `git diff --check` 通过。[最终核对摘要](../artifacts/incident-timeline-final-checks-20261024.json)保存原执行会话、JUnit摘要及范围。首轮Markdown检查的两份新文档格式提示经正常格式化修正；无前端变更，未重跑或重标旧构建／UI。

## 首轮TCP审核失败记录

[首轮父回执](../artifacts/incident-timeline-pg-cluster-d72c6ecea41a43d8bd84a2928f7a0d60/receipt.json)及[案例回执](../artifacts/incident-timeline-pg-2c42f11b76184c9c8f071c54c18e27c1/receipt.json)保持 `unknown`。该轮实际完成201→202→ACK203及正常API线程／lifespan／socket、engine／session关闭，但清理前原件审核失败，因此保留其新TEST库。

纯原件重放定位为验收工具的HTTP头表示差异：`http.client` 返回tuple，落盘JSON后是list，内存性能记录与刚保存的proof严格比较时误拒。只在采集边界统一为JSON原生数组；原响应字节、摘要、时间和比较断言不变。独立2项红测与[60通过／1实际资源跳过](../artifacts/incident-timeline-pg-header-json-green-20261024.xml)保留。保存后的首轮原件可以复核，不据此把原运行改标成功。

随后按原进程出生时间／精确参数、私有目录／所有者、实际实例system identifier、原数据库OID／标记及无其他客户端逐项重核，[独立后续回执](../artifacts/incident-timeline-pg-cluster-d72c6ecea41a43d8bd84a2928f7a0d60/post-audit-stop.json)确认只用原生smart正常停止。后续持有的PG句柄和本次pg_ctl各自退出0；不借此声称旧父进程已取得原退出。未DROP、强制断连或Kill，数据库、数据目录及凭据保留，原unknown回执不变。

## 第二轮独立正常TCP验收

全新私有PostgreSQL17.11实例、正常0044迁移、67表／102正常保护／13序列。合成201条运维Finding由正常 `append_finding` 写入；正常 `create_app` 的Uvicorn在线程中独占临时loopback socket，实际TCP读取，不是TestClient或独立API子进程。七项运行门禁均关闭，无Worker、外采、真实财务或浏览器。

原父执行会话75350退出0；[父回执](../artifacts/incident-timeline-pg-cluster-08bee16f50c143b2b69f0c61e961f496/receipt.json)与[案例回执](../artifacts/incident-timeline-pg-91523828cced4f3fbeda4d1c6d452872/receipt.json)均通过。原pytest27460退出0、1项实际测试通过；pytest suite为40.122秒（testcase38.771秒），父总52.547秒。所有HTTP原响应体、头、摘要、时钟和全库快照均单独保存。

201事件完整读取11页（20×10＋1），首／中／尾页分别3次预热、20次计时；P95取第19个升序样本。计时从建立连接至完整响应体收完，解析、摘要及写原件在计时外，不与单独tracemalloc混测。

| 页面 | 页序 |   TCP P95 |
| ---- | ---: | --------: |
| 首页 |    1 | 183.289ms |
| 中页 |    6 | 211.891ms |
| 尾页 |   11 | 180.590ms |

独立三次HTTP的tracemalloc峰值1407442B，范围含同进程API、客户端、校验与验收工具的Python混合堆，不是API RSS、PG内存或参考硬件结果。这是当前实现的TCP样本，没有改造前TCP基线，不声称TCP提速比例或SLA。

原事件精确闭合201→追加202→HTTP知悉203。追加后、知悉后旧水位第2–11页实际body SHA逐项保持，新首屏按原核对时点／游标合同验证，不伪称首屏字节固定。错误head拒绝，ACK幂等／冲突不追加；GET各阶段全部表、结构、保护及序列不变，写入只限预定两张异常表及原序列精确增量，其他12序列保持。知悉不是恢复。

正常lifespan关闭、线程结束、socket关闭、应用engine及案例engine／sessions关闭分别确认；清理前重验所有保存原件。父进程独立确认新TEST库名称及OID不存在、三系统库保持，再正常smart停止；原PG42876及pg_ctl33264均退出0。仅删除本轮可重建TEST库和成功实例凭据，数据目录／原件保留；不触碰首轮保留库、日常0033或其他服务。

独立纯重演再次复核134份实际body（131个200、3个409）的长度和SHA，1696份源码initial／final／当前三方一致，实际runtime启动源码指纹也匹配。父／案例回执SHA256分别 `ef502a8b8ae5740428e738a4e61143e5e1694a59923b96369865d5c9feee745e`／`9499fa298799d1fd70b3a5ebec65f41b2be4eac30d56a431e273fc665408e99a`；独立重演不替代原runner终态。

本单元不代表完整50／10／10、4核8GB参考条件、整页3秒、日批、多日稳定、产品备份恢复后的页面或完整T18／T19。无前端代码／构建／依赖／迁移变更，CPU、TCP和页面证据分别声明。
