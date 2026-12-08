# 比较来源生命周期

## 事务捕获与身份

0038正常继承0037，只追加独立安装marker并捕获comparison_jobs的实际INSERT／UPDATE，不回填旧史。pair_id为64位摘要，共享run_id扩大为64；新comparison-source/v1严格hash，旧来源合同仍严格UUID。不截断、不把pair转换为假UUID，不改冻结金融源码或旧事件字节。

稳定身份十二项包含pair、双方实际账户／绑定、policy、品种／币种／fixture、创建时点及venue／timezone。双侧H／末事实承诺、各账户全局W的原报告锚和当时估值blocker是动态上下文，不进入稳定绑定。W可以跳号，W0没有伪报告；blocked以外的估值行或无行均按原规则表示null blocker。

正常比较持有双方排序账户锁，估值写入也先持对应账户锁；触发器只普通SELECT，不取平台锁或反向账户锁。来源字段、数据库capture、报告原known／recorded及检查完成各自保留，不把触发器时点称业务开始或提交时点。未知reason落盘前闭合，不复制诊断原文。

## 原子投递与公开投影

delivery/v5仅消费新comparison家族，平台事件和逐来源回执同事务。选择没有回执的已提交行，不以全局MAX跨过晚小号；空批次仍验证原回执。HTTP和提醒读取不收取来源或联网；可变比较采样／旧ready补查／absence不再写该家族历史。

先生成comparison-projection/v1再参与平台哈希。只公开可见策略所有者、品种／币种、双侧H／W及不透明承诺，剥离私有run_id、pair和隐藏基准UUID，不公开inputs、原报告payload或金额。相同H不能换头，相同W不能换锚；稳定身份和精确OLD／NEW不可漂移。

## 原报告及估值复现

读取捕获双方H的不可变绑定、事实、命令及原回执，独立重放；开户摘要和命令revision／hash额外严格核JSON类型，不复演每项交易策略请求。W核对应账户精确原报告锚，不查询现在MAX或job。精确使用last_report_id，不选择历史最新报告。

比较按报告原known核日历、原heads／watermarks／blocks、引用和数学；再按源检查时点用捕获H／W／blocks重建inputs，摘要须严格相同。原日历仍须有效且未跨新收盘。最新incomplete估值不能被过滤掉而借更旧complete点；迟到经济事实、日历或行动变化照原比较规则使点invalid，不改写旧报告。

每个唯一被引用估值按自己的原R／known复现：核完整不可变报告、原前缀与账户状态，重建原来源门槛，再运行原valuation.evaluate。所有supplied价格先核原bar，即使后来因审批被拒；原封存审批独立推导accepted价格／行动及按原顺序去重的软拒原因。允许正常accepted≠supplied、缺价和不完整；不把原reasons直接当可信计算输入，不调用provider／今天的registry或带锁audit入口。

所有计算与元数据使用严格摘要和整数类型，防True与1或float别名。原R后事实不进入原估值重放；它们在比较固定H中仍可作为历史invalid依据。封存载荷无法忠实复原的歧义或损坏保守未核验，不弱化原金融写者。

## 状态、质量及同页展示

comparison-transition/v1分别表达普通waiting、原故障、未核验及完整／不完整报告核验。incomplete_verified只表明原不完整结果及缺点被忠实重现，仍为waiting、保留原故障，不代表恢复。只有严格晚于原故障／旧检查的完整verified ready才恢复；无原故障则closed。不从旧check补造丢失的原故障。

质量摘要包含明确起点，故总点数至少2，可比点至少1；双侧complete／missing／incomplete／invalid各自计数和等于总点数，可比点不超过任一侧complete。价格不一致点不超过不可比点，且可比＋价格不一致至少覆盖双方complete交集的下界。完整仅当全部点可比；不填缺点、不把缺数据当零收益，也不要求质量单调改善。

引用first／changed／unchanged不表示新建；complete A→incomplete B→回到旧A合法，报告时点和序号不必递增。已核验固定前缀跨故障、未知及ACK仍保留，同报告ID的原元数据和质量不能改变。后端写入／全流读取、前端完整已加载分页前缀均核验，不只比相邻成功。

核心检查、原故障、双侧H／W和质量摘要常显；原区间、报告／检查／平台时点、OLD／NEW和指纹向下同页展开，不增加二级页面或交易操作。知悉不恢复，不改金融修订。正常隔离PG、实际DTO跨栈、离线浏览器和持续运行分别验收，不能相互代替。
