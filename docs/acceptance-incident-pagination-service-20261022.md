# 当前异常历史真实分页有限验收

2026-10-22，当前0040新自有TEST库、正常8046 API与既有dist完成一次实际联验：异常列表20＋2条，单来源时间线20＋13个事件，四种宽度真实点击追加均通过。本单元补齐生产`limit=20`边界，不代表完整T19或持续Worker验收。范围与方案见[计划](incident-pagination-service-plan-20261022.md)。

## 实际流程与固定前缀

正常研究写者创建明确TEST历史窗口，封闭失败provider最多六次重试；另建正常blocked run，通过原逐来源原子投递生成平台历史。未直接补写journal或incident凑数。业务钟是合成历史输入；SQL捕获、投递、HTTP及浏览器均使用实际运行时间，不计自然15分钟重试或自动监测送达。

| 阶段 | 异常主体 | 选定时间线事件 | 全局水位 |
| --- | ---: | ---: | ---: |
| 首次读取 | 21，20＋1 | 26，20＋6 | 46 |
| 正常追加来源后新首读 | 22，20＋2 | 32，20＋12 | 53 |
| 精确知悉后浏览器读取 | 22，20＋2 | 33，20＋13 | 54 |

追加后旧列表／时间线尾页与原响应保持一致；合法旧head＋旧watermark仍可继续读取。错绑cursor返回400，旧head搭新watermark返回409，不暗换最新头。精确ACK只追加一个对应平台事件及一个序号；原故障快照不变，知悉不表示恢复。相同request命令返回逐字节相同回执且无写入，旧head或同request换绑定均409。

准备及ACK写入单独核对允许表和序列；四组纯读取／幂等拒绝阶段的62表、91保护、13序列完整逻辑指纹不变。原来源、逐事件投递回执及平台事件前缀保存并再次离线核验。账户、报告、金融及行情事实保持空；整个流程有正常准备和ACK写入，不称全程零写入。

## 浏览器与视觉

原执行85228终态exit0，一次流程内四项目均单次通过，零skip／retry／flaky／错误。1440×900、1024×768、390×844及工程305×844均走正常8046，无route.fulfill、测试时钟或未知路径兜底。页面周边行情明确DEMO；提醒选择TEST范围，并主动切“全部异常记录”，从首20条之外找到已知悉目标。

40个实际200响应保存原body字节、SHA及严格解析结果，与proof、生产分页校验和实际期望ID逐项匹配；32个资产下载摘要匹配原dist。四proof、JSON及JUnit一致，16张原PNG的摘要、尺寸、实际clientWidth与几何均通过。停止后重放原HTTP／manifest／proof校验仍通过，不仅信任回执的passed字段。

16张唯一原图全部逐张查看：桌面／平板8张，手机／工程305另8张。未见新增横向溢出、长身份裁切或追加控件遮挡。首20图只显示该页尾部与20／总数，不表示20条同时在屏；证据图有部分下半字段在镜头外，完整字段依DOM断言核验。本例没有金额字段，不声称金额UI验收；305为工程伴随，不等同320设备。

## 代码与离线检查

仅新增后端测试协调器／测试和浏览器spec／config；生产代码、迁移、依赖、CSS及dist未改。687项源码保护和10个dist资产跨运行及收尾一致。沿用原进程、租约和Windows Job工具，不放宽原HTTP白名单或期限。

最终纯测试61通过、1资源项显式跳过；默认浏览器4跳过，启用后的list及纯准入校验不算实际通过。Ruff、格式、TypeScript与新增浏览器ESLint／Prettier通过。真正四项目通过来自上述一次整链流程，不能与资源skip相加称后端62通过。前一模块全量前端6294／12跳过为[原阶段结果](acceptance-market-passive-details-20261022.md)，本单元未重新执行全量前端。

## 资源与原始记录

实际13:12:03.671109Z至13:12:54.977876Z，约51.307秒。新随机TEST库OID1179689，schema0040／62表／91保护；API根25488、监听50076在停机时按PID／创建时间重新取得并核验精确句柄后Kill／Wait，浏览器Node13184保留原spawn句柄确认退出。Node poll／wait均0、Job后代0，无强制浏览器终止。API精确句柄Kill不能称正常lifespan关闭。

root13:18:30.4028050Z与独立13:17:04.8910922Z确认测试PID不存在、4174／8046无监听、六个日常锚点及8000／5173／15432映射不变。维护postgres只读目录按本次精确库名／OID确认0库、0会话；独立13:17:44.298020Z再次确认。无日常业务SQL／HTTP、进程启停或0033升级，不强断连接完成清理。

- [实际总回执](../artifacts/incident-pagination-service-20261022T131203Z-1af7ddb3b89840c49f84051f69866522/receipt.json)，SHA `e870928cc440fd87028325a5451ab243d5ed1e94b8fdb764fe8dbe78e7003c36`。
- [浏览器原JSON](../artifacts/incident-pagination-service-20261022T131203Z-1af7ddb3b89840c49f84051f69866522/browser/ui/results.json)，SHA `6d9e4a7edff69b465effbf077d902d75db82e3126f0fd1a11d6ef12decc7d146`；[JUnit](../artifacts/incident-pagination-service-20261022T131203Z-1af7ddb3b89840c49f84051f69866522/browser/ui/junit.xml)。
- [最终纯测试](../artifacts/incident-pagination-service-offline-final2-20261022.xml)，SHA `2769a035085c81915b50017de06e3dbe2db857dd375ac05a3d0f1a157564958f`。
- [源码保护](../artifacts/incident-pagination-service-20261022T131203Z-1af7ddb3b89840c49f84051f69866522/source-guard.json)、[资源基线](../artifacts/incident-pagination-service-resource-baseline-20261022.json)与[最终资源](../artifacts/incident-pagination-service-resource-final-20261022.json)。

原始记录是本机忽略工件，不能视为Git分发附件。后端独立入口不带浏览器callback时只能返回`backend_verified`；完整passed还要求实际浏览器终态、原字节及后代退出。未知提交／退出／清理保留原unknown并保库，不被次级回执或清理异常掩盖。

本单元不启Worker、外采或监测；不证明自然到期、多日、金融恢复、真实行情、冷网性能或日常版本切换。完整T18／T19／T20／T24仍按各自待办推进。
