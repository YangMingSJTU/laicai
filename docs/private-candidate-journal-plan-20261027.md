# 私有候选资料包：分步接入方案

## 最小范围

仅接现有`real_finance_packet_cli export`的私有工程候选文件结果。保持原snapshot／view-context／calendar-receipt绑定、两字段stdout、退出码及candidate_only含义；不新增服务、迁移或金融许可，不把本机文件生成称为HTTP准备或浏览器下载。

先完成连接清理修复，再实现登记，最后运行新副本的正常CLI／API／页面链路。各步骤独立验收，不因后续材料未准备而掩盖已知错误，也不把纯测试写成真实来源通过。

## 前置：读取器归还清理

实际SQLAlchemy Engine／QueuePool加无外部IO的DBAPI，在原事务commit后的pool reset抛错时会吞异常。原读取器只靠logging.Handler见证；logger.disabled及全局logging.disable下，两项原红例仍返回typed合成Candidate。正常日志模式会拒绝。见[原复现](../artifacts/real-finance-packet-cleanup-muted-finding-20261027.json)，原`f359e5`退出1、2失败／7通过保持。

| 方案 | 代价与边界 | 选择 |
| --- | --- | --- |
| 强制打开或重配全局日志 | 影响其它模块，日志仍不能充当资源协议 | 不采用 |
| 新建候选专属pool观察器 | 重复事件归属、异常优先和拆监听逻辑 | 无需增加 |
| 复用既有PoolReadWitness | 在首checkout前挂载，覆盖原Session、事务及connection退出，按实际reset／invalidate／checkin判断 | 推荐 |

只修改读取器资源见证，保持原金融构造、许可、数据封存、事务隔离及原时钟。主ReadRejected、KeyboardInterrupt和SystemExit优先；后续清理失败不得覆盖主未知。attach、finish或拆监听无法确认时返回既有静态清理未确认，不交付Candidate。dispose_checked仍独立执行和判断；本次reset反例不证明所有空闲DBAPI.close或任意dispose错误均已解决。

必要回归包括真实QueuePool三种日志模式的干净／reset失败矩阵、主异常与清理同时失败、挂载／拆卸失败。socket、子进程、psycopg连接在纯复现中禁止；合成DTO只用于解析和资源生命周期，不注册成真实行情。保留原红结果，修改后另存绿结果及最终源码。

连接归还reset路径已[独立有限验收](acceptance-private-candidate-pool-return-20261027.md)：101针对、106独审及最终27590非集成后端通过，原红保留。另一个idle close矩阵确认：正常commit／reset后driver.close抛错，日志关闭时原读取器仍可能返回Candidate。它不由PoolReadWitness证明，另加owned dialect的实际调用后见证；保持原主异常、拆除监听／恢复实例属性，不能只听发生在调用前的pool.close事件。该路径随后也已[独立有限验收](acceptance-private-candidate-idle-close-20261027.md)，候选登记随后按下节完成独立正常链有限验收。

### 底层关闭检查的当前取舍

独立[原idle close反例](../artifacts/real-finance-packet-idle-close-finding-20261027.json)为`60d07a`退出1、2失败／7通过。三模式实际commit及reset正常，pool.close事件先发生，底层close随后抛错，engine_disposed仍触发；日志关闭的两模式错误放行。实际关闭前的事件和引擎已执行dispose均不能代替驱动返回。

复用既有owned_audit_engine的局部见证思路，只包裹本次新建、独占engine的dialect实例方法，在原调用之后核原连接closed。原方法异常或状态未知保留；connect／dispose观察、实例方法身份和拆除恢复分别检查。范围只限读取器，不修改共享dispose_checked、全局日志、SQLAlchemy或金融业务体；实际psycopg终止路径按已安装版本单独核对。新小见证比把日志强制打开或给所有数据库连接重建包装层更直接，适合本单用户入口。

该关闭切片已完成137项针对、142项独审及最终27626非集成后端回归；三日志模式clean／close失败、调用前事件顺序、原异常和主业务异常、关闭状态未知、半安装／恢复失败及实例隔离分别核。原reset绿与idle close红各自保留，不倒填旧验收；这仍不是任意传输故障下的硬时限、共享dispose全面修复或真实来源通过。

## 随后：CLI结果登记

当前实现和[正常链有限验收](acceptance-private-candidate-journal-20261027.md)已完成：后端27764通过／6条件跳过，前端9658通过／26条件跳过，新638输入／38资产构建通过。新合同／适配器／CLI／同页详情保持原关闭、未知及用途边界；真实冷副本、两次正常CLI、一次错配输入、正常API／四宽与原进程正常停止已独审。原seal路径失败、工具本机语言解析unknown、log_file_mode假定unknown分别保留；只修验收脚本参数及已核原值，不改原库配置，不把独立探针当完整正常链。

在原reader和writer都确认返回后，增加一个小闭合适配器，复用host journal的begin／finish／安全stderr通知。reader与writer各调用一次；默认关闭不增加原件读取。输出目录与journal不得重叠，登记失败不重读PG、不重写三文件、不删除部分目录或反转原业务结果。

writer已独占创建并重开核验candidate.json、review.md、receipt.json。新适配器仅有界重读receipt，绑定candidate ID、文件长度／摘要及原时钟；不把最多16MiB候选正文塞入64KiB元数据读者。公开对象和source／version引用采用本动作专属类型，不能全局放宽旧32hex引用规则。CLI操作者仍为local_program，不能由人工运行推断身份。

页面显示“私有工程候选文件”，明确未批准／未授金融用途。文件准备、登记确认、实际收取各有原证据；此入口没有HTTP下载，不接下载成功回报。读取失败、部分输出或清理未知保持泛未确认，不凭当前文件补猜对象或成功。

## 正常链路的独立门槛

正例须来自可核验的既有真实v2采集资料，复制到新的自有当前版本库；保留原193行、snapshot、观察及精确日历收据，不接管旧保留库、不插入合成real DTO冒充来源。先核可移植材料，再安排正常运行，不预先承诺材料齐全。

正常CLI两次写入两个新私有目录，独立核三文件原字节、原时钟、stdout／stderr及原退出；错误配对拒绝且不造输出。来源完整表／保护／所有序列状态无审计增量；正常API只读取实际新登记，四宽同页展开并独立查看截图。API／PG正常停止及原unknown分别保留。自然到期、多日、外部配置、口令轮换、Worker控制和完整P0继续单列。
