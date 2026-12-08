# 决策窗口来源生命周期有限验收

结论：0039有限单元通过。正常事务捕获、固定登记前缀P的原消费核验、逐来源原子投递与同页历史已接通；不等于完整T19、当前头持续Worker或真实金融许可通过。应用仍只有一个当前版本，日常0033未升级、重载或切换。

## 实现与边界

- `0039_decision_source_events`继承0038，新增独立安装标记及窗口INSERT／UPDATE捕获。新库60表、87个正常启用保护触发器、13序列；不补接入前历史。
- 逐window stream保留真实OLD／NEW、原epoch／日历／机会时点，210项闭合原因。P来自已登记事实，不等同可变账户头H；正常resume的P=H+1中间态只接受精确该resume事实。
- 命令在action返回后写入，因此提交后才核原完整命令。submitted验证固定P、同close唯一原submit、封存观察／行情及规划；no_trade验证精确原收据、原R及完整命令，不新增财务修订。missed／superseded只证明捕获终态和原窗口绑定，不冒称完整诊断因果、消费absence或四来源审批重演。
- v6回执与平台事件原子提交，逐来源反连接不跳过晚提交小号。消费不锁账户或读取可变窗口／金融job，不联网。基础数据库异常退出消费事务重试，不永久记录为未核验。
- 当前派生overdue继续只读，未持久化终态不叫missed。旧错过、故障、后继缺口与已核验前缀跨未知和ACK保留；新窗口独立，不恢复旧missed。旧采样交接按发生／检查较晚值设时间下界，不把overdue转称故障。

合同与取舍见[实现合同](decision-source-lifecycle.md)及[方案](decision-source-lifecycle-plan-20261021.md)。冻结金融、估值、比较环境摘要与前单元相同。

## 实际验证

| 范围 | 最终结果与工件 |
| --- | --- |
| 后端非integration全量 | 14312通过、1369未选中，204.67秒；`artifacts/decision-source-backend-final-20261021.xml` |
| 真实自有PG | 13通过，100.84秒；`artifacts/decision-source-delivery-pg-final-20261021.xml` |
| 前端全量 | 4428通过、12条件跳过；`artifacts/decision-transitions-frontend-final-20261021.xml` |
| 最终真实DTO跨栈 | 1通过；`artifacts/decision-transitions-crossstack-actual-final-20261021.xml` |
| 封闭浏览器 | 11通过，1440／1024／390及305工程伴随宽度；`artifacts/decision-transitions-offline-final3-20261021/` |
| 静态检查 | 后端Ruff及682文件格式、前端lint／格式／生产构建、浏览器严格类型及git diff检查通过 |

上述范围不相加。后端两个警告为既有TestClient弃用。独立历史183项和原结果兼容540项包含在后端全量内；历史敏感性红控6项按预期失败，不冒称生产失败或新增通过数。

13项PG由正常不可变写者构造历史TEST机会，使用实际SQL捕获和真实提交后读取；无Worker、监听端口、远程provider或触发器绕过。覆盖正常等待→故障→提交、独立无需下单、同检查时点后继缺口、截止missed及新窗口独立、开始前superseded、两种原消费晚修复、两种截止后原子回滚、v6平台追加／已flush回执故障、提交结果不明、双消费者、两种晚小号提交、不可变保护及sampler／只读overdue不覆盖历史。晚修复专门以窗口finish no-op模拟投影中断，金融事实／命令和SQL保护未替换，不冒称未注入的正常场景。失败插入只允许精确对应序列分配，其他结构和13序列逐一核对。

REGISTERED_VALIDITY_EXPIRED早于window_end是纯合同覆盖；当前同日历生产路径不能自然触发，不伪造PG成功。真实时区+08读取与UTC证明一致，HTTP读取前后业务指纹保持。

## 实际公开响应与视觉

最终封套：`artifacts/decision-source-public-api-limit20-20261020T212112Z-74580cd7b5b048aebcb3c47067567077.json`，60126字节，SHA256：

```text
ae4f742332bae3da70a9e8317ccfe9cc80d288b00fd28cb6cf2493a6df2307f3
```

正常ASGI GET实际请求limit20：六组列表分别1／1／1／2／2／1项，三组时间线4／2／3项，一次ACK保持原snapshot／状态并推进平台版本。前端严格解析原字节、连续边和知悉引用，没有改JSON、放宽decoder或新增自制密码学实现。不是冷网络API、浏览器直连PG或真实20条边界分页验收。

四宽共12张图保留。代理检查桌面及移动代表图；root另实际查看1440摘要、390展开依据、305摘要三张。核心转换、原故障／错过、窗口和口径常显，证据及时间线同页展开，无横向溢出；305是工程伴随宽度，不冒称真实320经典滚动条视口。

## 失败记录与独立资源核对

step1未到计划检查时点、step2以provider空值误当故障，修正的是夹具和断言。step3及diagnostic识别正常SQL Numeric保留小数位而封存值规范化的证明器误拒；新证明器使用重新核验的原数据库typed fact／bar规划并严格比摘要，未改冻结金融计算或用宽松数值相等放行。step4单主链、13项候选及13项最终各自保留，不改标前四次失败。

root独立读取七轮XML，31个精确自建库名／OID及连接均确认不存在。仅清理自建临时测试资源；原始业务库不动，验收工件保留，临时库不另留备份。资源回执：`artifacts/decision-source-independent-resources-20261021.json`。日常仍0033／OID648138／53表、190条行情、无账户及命令；原股票事实／收据／计划、六个进程启动身份和三个loopback监听均与前单元一致。

## 后续

当前头工具元数据已更新，但尚无本轮真实持续Worker验收，不能继承0034的旧结论。优先补当前Worker自然复查／恢复时新增来源日志和序列的精确增量oracle，再独立验收正常API monitor自动投递和检测后可见性。安全持久审计、多日、真实来源／授权、完整产品恢复和T19总项仍待验。
