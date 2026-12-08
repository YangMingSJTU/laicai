# 账户读取与同页基准去重：有限验收

## 结果与边界

2026-10-25，新自有 `0045_stock_cash_evidence` TEST 库通过正常业务读取、PowerShell 启动／复用／停止、真实 TCP 与四宽构建页面联验。账户命令按32条有界预读，仍完整重放和核验；收益比较与独立基准共用本次账户读取的一份基准结果。

本轮不运行 Worker、行情来源或金融计划，不改日常／保留库，不赋予真实模拟权限。67条策略事实主要是暂停与归档操作；基准保留原 submit 与预留现金，未生成成交、分红、估值或比较报告。它证明读取和页面去重，不代表非空金融行动、参考规模、常驻、多日、整个 T16 或 T19 完成。

## 实现

- `execution/accounts.py` 每32条原事实预读完整命令 ORM 对象，只持有当前批；原 `Session.get`、事实顺序、全部守卫和错误优先顺序保持。预读禁止 autoflush，不刷新或驱逐已有对象，不投影部分 JSON，不缓存可信结果。正常命令 SQL 为原开户查询加 `ceil(N/32)`；缺项失败可保留额外原 get。
- 账户 DTO 和读取代号在一个 Query 数据包中原子发布。本次挂载、完整身份、账户状态和每轮成功 admission 共同约束基准读取及当前比较目录；同毫秒且 revision 不变的显式刷新仍重读目录。
- 两个区块保留原布局、金额和展开入口，共用一次 fresh 读取。两区块按钮或账户刷新均共同撤旧重读；未知写入期间不替换命令身份。不可变报告详情／区间／导出键不变。
- 实测发现桌面／平板刷新按钮32px，局部补足44px。浏览器在当前比较目录及实际响应正文保存后才触发下一轮刷新，未延长原6秒断言、30秒用例或90秒全局期限。
- TEST 日历准备改为同 UTC 日合法开盘，并从同一对象生成 readiness 样本；覆盖00:20、01:20、06:20、16:20准备路径，原16:00输出不变，精确午夜负例仍拒绝。未改生产日历、实际锚点、价格、执行日或时间规则。

设计见 [账户读取方案](account-read-performance-plan.md)。`accounts.py` 属于冻结金融源码；旧绑定继续按原规则失配，不改写保留账户的环境指纹。

## 原始成功链

根命令：

```powershell
backend/.venv/Scripts/python.exe scripts/accept_account_read_performance_pg.py --run --with-browser
```

- 原根 session `35154`，起始 chunk `6f88f6`，终态 `5e5664`，exit0，`ACCOUNT_READ_PERFORMANCE_PG_PASSED`。
- 父目录：`artifacts/account-read-performance-pg-cluster-225796e1b2ff4f209e7d46bfc5395108/`。
- 业务目录：`artifacts/account-read-performance-normal-f88b3dd9ff1b4eb284404b3c147c9fc3/`。
- 实际区间06:42:38.718378–06:43:31.491807 UTC，54.922秒；同一新有主实例，固定 API8056／PG15432。
- TEST 库 `laicai_test_process_5ed48ba7533047a6a35f5ae68b389052`，OID16384，owner `laicai`／10，system identifier `7700492215035437368`，独立 marker `laicai-process-smoke-owner:edefc63dbd7c4b4d8b8c3411aa588295`。
- 基准配对 `9a702a34da824802de7903286b72d6dd8848e9ee8929aecd0a3b7fe3a752922c`；策略账户 `842b7bdd-f85a-40eb-9b54-335223fa92d7`，基准账户 `d4684a1f-2e5a-4e82-b743-0957bc587bb7`。均为本轮 TEST 身份。

正常 TestClient 中独立 SQL 观察得到策略命令查询4次、含双方的基准读取6次。完整 DTO、账本与命令前后保持；第67条命令的脏对象仍以 `FACT_COMMAND_MISMATCH` 拒绝，退出只读事务后原库保持。这个计数来自 TestClient，不冒称 TCP SQL 计数或整体耗时收益。

正常 API 的 start／reuse／stop 三条原 PowerShell 子命令均 exit0，另存实际 TCP 账户与基准正文、头和完整 DTO。API 原 server／launcher 句柄退出、PG 原进程退出、owned 库名称及 OID 缺席分别核验；69表／106项保护／13序列的完整前后快照保持。父原件 `cleanup_confirmed=true`；系统库及实例数据目录保留，不宣称删除所有实例数据。

## 构建页面与证据

四个新 context，1440×900、1024×768、390×844、320×844，使用实际 API 和当前 dist，不拦截造响应、不启用 Service Worker。

每页2次账户 GET、4次基准 GET：初始1次，收益刷新、独立基准刷新、账户刷新依次成为2／3／4。两区块身份和完整金额与实际 DTO 一致；只允许明确的同源 GET。每个已观察文档、API 与资源响应均保存实际正文，108份共4,979,040字节，未以预期或计划哈希替代。

`browser-execution.json` 原 exit0、descendants confirmed；原 JUnit／results 四用例通过，四份 proof 和四张实际展开图归属分别匹配。几何检查使用 `documentElement.clientWidth`、实际文字和控件矩形，两个基准区块的刷新及四个summary均至少44px，无横向溢出。顶部账户刷新共用44px样式且实际图可见，但未单独留存矩形，不冒称三个刷新入口均有独立几何证明。展开内容自然纵向阅读；不声称所有区块同屏、每一标签同时无遮挡或实际点击命中测试。

`checked_at` 是每次真实读取时钟，比较完整 DTO 时仅去掉该字段，并独立校验收取时间。原31.25ms跨 Node／Python量化界限未改变，不是生产间隔或延迟 SLA。请求异常、正文丢失、闭集外请求或未知 runner 退出均拒绝通过。

实际图：

- [桌面展开图](../artifacts/account-read-performance-normal-f88b3dd9ff1b4eb284404b3c147c9fc3/ui/desktop/expanded.png)
- [平板展开图](../artifacts/account-read-performance-normal-f88b3dd9ff1b4eb284404b3c147c9fc3/ui/tablet/expanded.png)
- [手机展开图](../artifacts/account-read-performance-normal-f88b3dd9ff1b4eb284404b3c147c9fc3/ui/mobile/expanded.png)
- [320px展开图](../artifacts/account-read-performance-normal-f88b3dd9ff1b4eb284404b3c147c9fc3/ui/narrow320/expanded.png)

四图已逐一实际查看；每project保存27份／1,244,760字节，共76份API、4份HTML、28份资源。30项当前dist清单与原manifest相等，实际收到的每页7项资源逐份匹配。独立复核见 `ui/independent-audit.json`（SHA256 `68c0e1647fc2a7c3b420441c9b6f807672f0da619967004e306d54732de18aba`）；审计自身离线退出不替代原浏览器runner终态。完整展开图高4971／4961／7248／7680px，固定页头及当前焦点跳转控件可在当前滚动位置覆盖一小条区域，未据此声称整页同时无覆盖。320px不冒称含经典滚条的305px工程伴随宽度。

## 回归与原失败

相关后端纯 ORM 与金融组合212通过／2项显式PG跳过；同页基准最终339项、44px局部相关109项前端通过，范围重叠不相加。browser oracle56项、父编排组合137通过／1项默认PG跳过；默认跳过不算实际联验。

最终当前非integration后端：原 session55161，终态 `cac6eb` exit0，**24248通过／5条件跳过／1486未选中**，355.22秒。XML为 `artifacts/account-read-performance-backend-full-20261025.xml`，SHA256 `cbac12524ab67963c4c9e5b2646c62f9e142d89534ffebf121779ff42e452a30`。五跳过是3项Unix权限专测及2项独立Moutai进程opt-in，没有冒充实际PG或本轮浏览器结论。Ruff lint与1072文件格式检查、前端lint与src／专用e2e／配置Prettier检查均原exit0；独立新构建原exit0。

1921项源码initial／final／current逐项相等；两份manifest原SHA相同。全库前后、双方完整245,729字节账本、原SQL参数与批界限、真实TCP两份正文、原PS／双API句柄／PG退出及owned库缺席已再开原件独立复核，见 `independent-account-read-audit-20261025.json`，SHA256 `ed527980deba3c4eee0b0eaecef962296fb3c90b15cef8ca288d17612e90cda0`。单次TestClient观测144.5073／101.1082ms仅为该输入单样本，不据此给出加速倍数、P95或TCP成本结论。

四轮原失败及独立停止补件保留，不升级旧结论：

| 原父目录后缀                       | 原根终态       | 原因及保留边界                                                                                                                                                |
| ---------------------------------- | -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `28fe73cbf38f48b7a3b8a330a580f336` | `cb027b` exit1 | TEST 日历覆盖不足；未到API／浏览器。独立 `a13f48` 正常停止PG，原receipt仍unknown。                                                                            |
| `10abdc4838c54a7d8c8933ac320c1238` | `e6f8a0` exit1 | TEST准备生成不支持的隔夜session；未到API／浏览器。独立 `02e01b` 正常停止PG，原receipt仍unknown。                                                              |
| `64071cc2b4cf4da4a6de451ce23e337d` | `d601c3` exit1 | 后端正常链通过，browser callback目录错误，Node尚未启动。首独立stop `36afca` 因子环境缺LOCALAPPDATA失败；新补件 `560536` 精确正常停止API／PG，不改两次原失败。 |
| `4150ce42cbc8482b880c65e22849d9eb` | `f1c2c0` exit1 | 实际页面3失败／1通过：32px按钮与过早刷新取消目录。独立 `79dd8a` 精确正常停止API／PG；原浏览器exit／descendants未返回，继续unknown，不宣称此轮完整资源收尾。   |

这些旧测试库、实例数据及私有凭据保留。没有猜测或终止旧浏览器 PID，没有回填原 null 退出码。已知旧失败不因第五轮通过而消失。

构建原 session35650 的终态在上下文截断后不可确认，另存unknown；独立新构建 session35431／`10166f` exit0。记录见 `artifacts/account-read-build-observation-20261025.json`。最终构建、lint、格式与源码独立复核分别留原终态，不把 dist 存在当作构建成功。

## 后续

继续参考规模／长历史的成本与页面窗口、非空金融链和多日稳定性；不得由32条批次界限推断完整请求内存、RSS或成本恒定。真实方向预测独立用途复核见 [10-25记录](baostock-prediction-use-review-20261025.md)，真实 formal／到期评估仍待合法窗口和原来源事实，不以本轮 TEST 账户代替。
