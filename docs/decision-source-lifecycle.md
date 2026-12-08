# 决策窗口来源生命周期

## 捕获与前缀

0039继承0038，独立安装marker，捕获decision_windows实际INSERT／UPDATE，不回填接入前历史。私有`platform-decision-source/v1`以window64位摘要为stream；每个新window或resume epoch独立，不把账户最新窗口当旧窗口的恢复。

七项原行投影保存实际OLD／NEW，稳定上下文绑定账户／发布／resume、原日历承诺、五个机会时点及创建时点。动态P是该SQL时点已登记的同账户不可变事实前缀，不是最终账户投影头H。resume正常先插事实及窗口、后推进账户头；仅允许精确该resume比头多一条且previous_hash一致的中间态，不能泛容账本落后。

命令在action返回后才插入，capture不要求它提前存在，consumer提交后再验证完整固定P。no_trade另封精确原receipt的ID、全局sequence、原R、末事实／状态承诺及消费时点；R可以小于P，不借后来查询到的未来收据。来源reason按210项静态闭合，普通等待仅原六种状态／原因配对，未知归固定码，不保留诊断文本。

## 投递与公开边界

delivery/v6沿用逐来源原子回执与平台事件同事务。反连接没有回执的已提交source，不用MAX水位跳过晚小号；空批次亦核原回执。业务锁序command→account→window不变，触发器普通SELECT，不取平台锁；消费不反向锁业务、查可变窗口／研究任务或访问provider。

先生成`platform-decision-projection/v1`再参与平台哈希。公开可见账户／发布／品种、原窗口时点、登记前缀P与不透明承诺；原order、command key、resume fact、隐藏pair、研究／readiness原payload与金额不公开。客户端核公开字段和整条已加载连续边，承诺作为服务器核验后的opaque引用，不自称重新计算私有材料或密码学验签。

sampler与absence退出该家族持久历史。当前alerts／attention仍只读派生DECISION_WINDOW_OVERDUE，明确“过截止但尚无持久化终态更新”；自然时钟流逝不制造source或missed。HTTP GET不消费、不写历史、不联网。

## 三种结果核验

共同先核不可变身份、固定P的完整事实／原命令锚及原resume／日历，复算window绑定和原五时点，不取当前epoch或账户投影。

| 终态 | 明确核验范围 |
| --- | --- |
| submitted | 原submit事实、scheduled请求／完整命令响应、同close唯一性、原注册观察／封存行情及规划；尚不等于成交 |
| no_trade | 精确原收据、原R前缀、注册观察／封存输入及规划、原完整命令；不新增金融修订，不表示现金释放 |
| missed／superseded | 捕获终态与原窗口绑定；没有独立消费收据，不冒称完整诊断因果或未观察到的消费absence已重演 |

原readiness身份、时点及摘要一致性另核，但不称四类来源审批已重新执行，不授权真实模拟。严格JSON类型与摘要拒绝整数／浮点／布尔别名；基础数据库异常抛回消费事务重试，不固化为一次永久未核验回执。

submitted／no_trade修复检查可晚于原截止，原事实／收据仍必须在原机会内，旧命令和消费时点不替换成本次dispatch。私有合同允许REGISTERED_VALIDITY_EXPIRED早于window_end；当前同日历正常生产路径的有效期在下一收盘，因此此提前终态只做合同测试，不冒称PG已正常触发。superseded可早于window_start，不能人为改时钟来套统一终态规则。

## 历史及同页展示

只有同窗口、晚于原故障的已核验消费检查才可显示恢复；superseded只是原窗口终止，missed永久保留历史错过。新missed必须绑定当前真实missed来源的原码／原时点，不能把早先blocked或unknown伪造为旧missed。知悉不恢复、不改结果。

NEXT_COVERAGE_MISSING是原终态后的后继登记缺口，不改原提交／no_trade／missed。它可以由同一last_checked_at的第二UPDATE产生，不编造独立发现时间。historical标记保留错过或原终态后继缺口，错过标签与缺口标签分开；无依据不得从false变true。

旧采样交接保留精确原提醒，检查时点不能早于其发生／原检查两者的较晚值；旧派生overdue不能转称故障。已知旧终态不能被较早active边覆盖；旧后继缺口在对应新来源缺口边收取前也保持open，不能借第一条终态边短暂关闭。

已核验前缀和同窗口消费引用跨未知、故障及ACK仍保留；相同P不能更换完整承诺，同原消费不得改时点或元数据。终态不编造回active的重试链，后续窗口只表达独立登记，不证明某个旧窗口触发它或覆盖全部中间机会。

核心转换、原故障／错过、原收盘／起止、核验口径常显，OLD／NEW、原消费及来源／平台时点和指纹向下同页展开。正常PG、最终实际DTO跨栈与四宽离线浏览器已通过[有限验收](acceptance-decision-source-lifecycle-20261021.md)；当前头持续Worker、自动送达和完整T19仍分别待验。
