# 股票 EPS TTM 与平均 ROE 有限验收

## 结果与口径

600519报告期财务区已补齐EPS TTM和平均ROE，收入、净利润继续保留。四项核心常显，原值与说明同页展开；仍明确查询2026Q2，期末2026-06-30、公布日2026-08-15分别保存，不称最新财报，不用EPS重算PE。

| 项目           | 本轮实际原值         | 展示口径                                           |
| -------------- | -------------------- | -------------------------------------------------- |
| EPS TTM        | `65.142936`          | 元／股；核心保留四位小数，原值可展开               |
| 平均 ROE       | `0.179543`           | 原比率；对应17.9543%，核心约17.95%，非加权、非年化 |
| 主营业务收入   | `92278072083.210000` | 来源报告元人民币                                   |
| 来源报告净利润 | `46033330566.780000` | 来源报告元人民币                                   |

单位按[方案](stock-financial-metrics-plan-20261025.md)中的官方定义、样例与代数核对规范；比率单位是推导结论，不冒称供应方另行列明单位。七来源操作不增加，v1/v2原合同与事实不改写；无新迁移、金融计算或许可扩大。

当前来源／parser为`stock-profile/v3`／`600519-display-profile/v3`，只读`stock-profile-read/v3`内含`stock-profile-projection/v2`，`source_contract`仅v3；刷新GET为`stock-profile-refresh/v2`，新三键为`stock_profile_refresh.v3.*`。四个新数值／单位键全部必填，负值、零、未报与无行分别校验。旧事实只验证原ID，不作公开回退；旧未决或有v2前驱却缺失旧终态键时阻断首采，不能借新命名空间重置unknown。

## 独立 TEST 正常链

第三fresh父入口原退出0；正常CLI实际收取七来源，8057正常PS启动API并服务独立构建，1440／1024／390／320四宽通过，再正常停止API。

- 前驱明确为合成v2测试输入，以真实当前时间前五分钟构造七收据；旧v1三键为已完成／未来12小时。普通INSERT使用正常保护，未关闭触发器，不能称前驱是真实新采。
- 新v3来自正常`stock_profile_collection --once`，结果published并绑定实际快照／收据。旧行、旧键保留，物理ordinal为1→2；新成功继续原12小时规则。
- API启动／读取／停止阶段69表、106保护、13序列指纹保持。三条手动GET正文10,284字节；浏览器68条GET200均保存实际正文，共4,247,692字节，四宽各两图共8图及实际几何已保存校验。没有缺正文用预期值填补。
- 来源CLI、API启停三条原始子进程退出0；API双持有原生句柄退出0，浏览器原runner退出0且后代终态确认。候选收据清理前落盘重开，之后自有库正常删除；私有PG原进程和smart-stop命令均正常0，口令临时文件删除。
- 1935项所列源码初始／结束及独立复核时工作区一致，30份独立构建资源保持。该源码目录**不含PS**，不据此声称本轮封存四份PS初终。

原件位置：

- 父：`.local/test-stock-financial-v3-e6d99747b95d405688b57674247f0eda/`，原入口`artifacts/run-stock-financial-v3-pg-20261025.py`。
- 正常案例：`artifacts/stock-financial-metrics-normal-8d2da0c8a77a460b9a303d68703e9e48/`；原收据SHA256 `19d4b66fa727c3efaf1d040b24f8d16c3fd70b7e2079921c9f9c1f90832d3d81`。
- 四宽原件：案例内`ui/{desktop,tablet,mobile,narrow320}/proof.json`及PNG；原`results.json`、`junit.xml`与`browser-execution.json`分别核终态。
- 前置66项PG在首父完成，第三父仅核原XML并引用；原SHA256 `57f79b190c8f131c6908bf726e34f3758053044b9e2402c44f036d4813ecc088`，不称第三次重跑。

原入口会新建TEST并实际读源；重演须满足空闲端口与日志前置条件，不能覆盖旧unknown或其原件。已保存产物可单独纯文件重放。

## 回归范围

1167项profile纯回归、66项实际PG、24项浏览器原件oracle、19项正常链工具纯回归分别记录，范围重叠不相加。前端374相关项与上述4项正常页面通过。最终非integration后端原退出0：**24436通过、5跳过、1493未选中**，349.19秒，XML为`artifacts/stock-financial-v3-backend-full-20261025.xml`，SHA256 `65a87857ceb58e42486e64ccc658e3a157c691cb422631bce9844f92f39f7c9c`；全backend/src及tests的Ruff通过。未运行本轮前端全量，不以默认跳过代替实际通过。

## 个人运行切换与独立观察

已有自用PG15433／0045库保持。旧研究Worker先正常暂停；10-25北京时间16:40:07–33按原票据停止旧API、正常v3 CLI采集、启动新API／research-only Worker并核ready。六条原CLI／PS命令退出及其原生结果均0，旧API双持有句柄正常0；新API／Worker保持运行。API实例`e72afab9-7562-48d9-ada2-e05a0675b319`，Worker实例`4174d7bc-f5f9-4c25-8da7-e7685c1fa91d`；这与上面的TEST案例分开。

新真实收据为`107f4b10d4b3df49728b98e7cc71e8c395be97674b5a016a9f9bde4000139237`，原v2行保留，总计2快照／2收据，没有把旧行补字段或改版本。16:43的独立观察保存10条GET200、79,438字节，九条有no-store，ready原本没有该头。profile／refresh／独立cash／daily及七来源时钟已核；monitor当时第4周期、原60秒计划、sample／no_pending，扫描10项fresh、5项金融not_scheduled。它只说明该观察窗口，不将08:44:48Z到期的状态当作后来仍fresh。

旧三键在当场曾比较，但16:43记录只有结果布尔；**另于08:47:27.698957–.743723Z独立只读保存三条SQL原字符串和值**，与原baseline相同，不回填早先证据。旧next为19:00:20.151084Z，新v3 next为20:40:12.662958Z（北京翌日04:40），尚未等到自然执行。ETF原收据的2.943992%及独立股票日线／现金依据保持。

本机原件位于`.local/current-20261025-71267d8631e04352bff09962033d3ae5/stock-financial-v3-runtime-7c95ac17c6df421da0f694d4d99eeb14/`。正常切换看`status.json`，成功观察看`http-observation-899708191b424734ac313f88e6311eea/current-observation.json`；稍后旧键复核为`original-v1-schedule-recheck-d40c51f00fcd4c2c9880f14f3ddf3244.json`。原始凭据不进入本文。

实际8000新版财务区与独立cash已目视；下图属于正常自用来源，不是TEST夹具截图。

![当前自用股票财务区](../artifacts/current-local-stock-financials-live-20261025.png)

## 原失败与剩余边界

- 首normal `90b744e2ec324cd782516e6bc3568873`因两项UI断言／首列并列判定问题保留unknown，后续独立正常停机并保库，不改原收据。
- 第二normal `4e0515690a52420f98df4c8db3d8e1f6`四宽已通过，但helper错误引用非模块导出的`ExpectedIdentity`使最终校验失败；API原双0不变。后续PG smart-stop为0，归档包装又报private-required；后来同hash迁存日志不把其外层unknown改绿。第三fresh通过不能回填它。
- 个人HTTP首次脚本漏`view_context`，422正文未采，仅前六份成功正文保留；第二`http-observation-e84c0ca1964f43d0b241b07095892549`已存十份200正文，但Decimal／字符串比较脚本错误；第三新观察才为verified。

本模块不证明上游七响应原字节独立重放、独立日线新采、非空金融重建、TEST Worker、备份恢复、自然12小时下次核查或多日稳定性。个人Worker已正常装载不等于下一次来源采集已执行。年度现金实施／支付、股票完整TTM、真实formal发行／到期、真实模拟及T18／T19／T24总项继续未完成。
