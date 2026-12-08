# 预测逐记录用途复核与首屏有限验收

2026-10-26：工程绑定、隔离PostgreSQL回归及闭合夹具页面通过。T22真实正式发行、交易日到期评价仍待验，不以本记录代替正常来源／API／持续Worker联验。

## 实现与界面

真实formal／backfill的当前合同必填`use_review={review_hash,payload}`；TEST明确为null，无旧字段默认值。完整十二字段、四份原收据、八项用途边界及原`+00:00`字符串逐条冻结，使用原`a578…0cf9c`摘要。复核进入input_hash／预测身份，评价承诺完整原预测。新发校验精确来源／原证据摘要／证券／年份／日历／目标和生成时点；原幂等不重绑今日复核。缺绑定旧事实在完整汇总、评价、提醒和读取中明确拒绝，不迁写或回退。实际模型序列化前递归核对隐藏字段；成熟价格也须匹配原复核来源。

无迁移，仍为`0047_calendar_receipts`。本次后端源码指纹`1c8f98e43f92097f4575d8f22bdbc4f7cbb06c41a11399df0e636277d0c59bbb`；它仅标识本轮版本。原行情seal、冻结金融核心、导出许可和模拟门禁保持。

焦点页常显品种／版本、真实或TEST／正式或回填范围、门禁短结论、完整统计和首条记录。完整身份、原门禁原句及逐记录来源在同页展开。唯一手动输入核对组件保持稳定挂载，位于记录和原追加控制之后；GET、分页、权限、原key与App滚动所有权保持。

旧构建1280／1440×900初始首屏核心最下沿约995px，真实断言失败。新构建两宽scrollY=0、固定导航下方，统计及日期／方向／状态／目标期限／成熟时点最下沿686.125px，小于884px边界。390／320自然下读，展开控件至少44px，不缩字或裁完整URL／hash。

## 验证原件

| 范围 | 有限结果 |
| --- | --- |
| 后端全量 | 25761通过／5条件跳过／1519未选中；Root `2fb43c/41767→a35927 EXIT0`。[独审](../artifacts/prediction-use-review-backend-full2-independent-audit-20261026.json)核362生产文件及其中8个改动文件与起始封存相同。 |
| 当前PG集成 | 新自有TEST集群精确57项通过／零跳过，Root `1e6643/6230→4e23f4 EXIT0`。[独审](../artifacts/prediction-use-review-pg-v4-independent-actual-audit-20261026.json)重开48原件、5命令／10streams，原Popen与native退出均0，5句柄BOOL关闭成功，PG正常smart stop。base／admin／data保留。 |
| PG边界 | 70表／108保护／13序列定义保持，20金融表保持；两迁移预置品种原行逐字同，仅新增5个TEST品种。5数据库完整身份库存前后同、其他连接0。子库清理限原fixture断言，不称外部逐子进程观察。 |
| 前端全量 | 8990通过／26条件跳过，原两DOM workers／原期限，Root `98b1b4/42570→c01dfd EXIT0`。[原结果](../artifacts/prediction-firstfold-root-final-results-20261026.json)。344项相关回归不与全量相加。 |
| 构建页面 | 独立31文件构建：首屏1440／1280／390／320四项、完整复核1440／1024／390／320四项通过；最终136实际body、272headers、16PNG／16DOM及context三个关闭标志已[独审](../artifacts/prediction-firstfold-independent-review-20261026-910a64231d9d436ea0add46360285da0/readmission.json)。各document1、五类GET各1，无晚到额外请求。 |
| 视觉 | Root查看1440原初始viewport；[独立复核](../artifacts/prediction-firstfold-independent-review-20261026-910a64231d9d436ea0add46360285da0/visual-review.json)查看12原图及12原像素切片。窄屏收据、链接／hash与八标志换行可读。展开长图含sticky导航合成外观，首屏结论只据原viewport图。 |

浏览器为封闭`route.fulfill`合成DTO，不是正常TCP／真实发行。原Playwright runner退出0和context关闭分别确认；未另持Node／Chromium原生句柄，不声称外部进程树验收。日常`frontend/dist`31文件保持，本轮不切日常API／Worker或数据库。

## 原失败与待验

首轮前端全量两项旧夹具把TEST身份直接改为real而缺当前复核，原失败保留；改用独立合成real wire fixture后完整重跑。旧32px控件、旧首屏和旧阅读顺序反例分别保留。预览PG fixture失败体仍清理子库的缺陷已用真实pytester反例修复；失败／跳过／缺报告／未知保留其自有目标。

PG v2误拒系统默认注释，v3误把迁移预置品种当新增TEST；两次parent unknown与独立正常停止分别保留。v3原57项已通过，不等于其parent通过。v4仅修完整原行准入，不缩57节点或延长240／600秒预算，不重标旧unknown。

两次真实发行准备停在正常metadata CLI，无API／Worker或预测产生。独立阶段诊断只确认其自身SDK登录连接／发送成功、接收超时、自然退出并关闭，不能反推两次CLI原因或全局故障。未绕锁、改socket期限或倒填正式窗口。真实发行、后续实际到期价格、自然评价和持续运行继续待验。
