# 本机0047运行增量（2026-10-26）

本机应用已按正常启动入口恢复为0047：API8000与research-only Worker使用`be5b94bd924bf847c183ff0c1c24d72b5034af07f4f9f522ea54bbfa288747d6`启动身份，API托管31份新资产，原PG15433及自用数据库六身份保持。当前active来自独立显式resume；此前三次unknown及各自完成的有限步骤分别保留。

## 当前服务与指针

原resume会话`14291`最终`d1f9a9`退出0，case为`current0047-resume-0fe06c71b07f4e1a9acbefb45fd06cf3`，原`result.json`状态`active`。窗口为2026-10-25 **21:08:02.695359至21:08:48.619031 UTC**，即10-26北京时间05:08。

| 项目 | 原运行记录 |
| --- | --- |
| 页面 | [本机市场页](http://127.0.0.1:8000/?page=market) |
| API instance | `c074f6f9-1e9c-4053-b595-905fa48007ca`，原server PID20600 |
| Worker instance | `86d8628d-eac9-4b8e-bebe-7342d5df3be8`，原worker PID38388 |
| Worker范围 | `platform`／`research`，concurrency1、wait、research_only |
| 结构 | `0047_calendar_receipts`，70表／108项正常保护／13序列 |
| 原数据库 | `laicai_current_20261025_71267d8631e04352bff09962033d3ae5`，OID16384、owner `laicai`／OID10、marker null |
| 原PG | PID24412、端口15433，system identifier `7700496648866530768` |

`active-runtime.json`最后指向上述resume目录内的新environment、API ready和Worker ready原件。先完成正常启动、两轮相同ready、实际HTTP正文、子命令退出／持有句柄关闭和原指针身份核对，再发布指针；新记录不覆盖父case的unknown原件。原0046／e633运行事实仍见[历史记录](local-current0046-t20-runtime-20261026.md)。

## 三次unknown与已完成步骤

| 原case | 停止位置及事实 |
| --- | --- |
| `54229d22bd994f759011f2fea6b6b6ad`（v1） | 在在线只读快照准入时漏列现有0029的`contype=t`约束触发器；未进行dump、测试PG、旧服务STOP、迁移、资产替换或指针发布。原unknown保留。 |
| `8f07b504feac4f74aa4a1fb07af06eee`（v2） | 在线导出快照的dump／真实副本恢复及副本0047迁移已核，测试PG正常退出；进入normal-old-stops后，通用原件读取器把正常Codex MSIX AppData路径重定向误判。STOP尚未发出，原API／Worker和原库未迁移，原unknown保留。 |
| `da02512f1008413c992edefb9cb7bfab`（v3） | 旧API与Worker均正常STOP、各原server／worker及launcher双退出0；原库正常0047迁移已通过精确差量核对。旧／新dist两次rename已完成，随后复用助手的旧全局`NEW_DIST`后验比较误判，未启动新服务或发布指针。原case保持unknown，不称已回滚。 |

v2已完成部分见[独立预演原件审计](../artifacts/current0047-v2-rehearsal-independent-audit-20261026.json)。v3的正常STOP、原库迁移和备份原件见[独立审计](../artifacts/current0047-v3-stopped-migration-independent-audit-20261026.json)，SHA`9847948fcf22f3793a1a816e62aea706d19bfd4176f32b947df7f4513829b4b7`。它确认这些原步骤，不将v3整体改标成功。

## 迁移与两份不同备份

原库迁移发生在v3。原69表业务行保持，仅`alembic_version`由0046变0047；新增空的`market_calendar_collection_receipts`及其约束／索引／函数和两项保护，总数为70／108。原13个序列定义和停写状态、原Instrument完整行及目标六身份均保持。没有补造旧日历收据、改旧行情seal或刷新原时钟。

维护前在线预演dump为3231249字节，已实际恢复到独立副本并完成0047迁移。源在线RR快照的69表与定义按同一导出snapshot核对；活写序列状态是独立非MVCC观察，没有用它们作源／副本相等的门槛。

旧API／Worker正常停止后另做的最终dump为**3231217字节**，SHA`33a9307201045c945fc31e6bb998e3ccace382dafc8bca894ed65f6516cbc6dc`，只完成TOC核验，`restore_tested=false`。它没有继承另一份在线预演dump的恢复结论；两份归档、副本和原证据保留，没有自动回滚或删除原库。

## 显式resume实际执行了什么

恢复执行器为`b58b211a0f7c350e7cf1f5011d419f294ad21d64dd5752a074b6745f3124dc13`。其[最终静态审阅](../artifacts/current0047-resume-final-peer-20261026.json)SHA为`b130646266e6be0a9aab4ed6875257fe118b349a532f6e6e012762fb0ce63c07`；该记录是静态／纯验证，实际退出另由原resume回执证明。

resume明确保存`old_stop_run_by_this_resume=false`、`migration_run_by_this_resume=false`、`asset_swap_run_by_this_resume=false`。它先核已完成的0047状态、正确新dist／staged资产和保留旧dist，再调用正常PS启动API与研究Worker，完成双ready、HTTP及最后指针；没有重跑旧STOP、dump／预演、迁移或swap。

[实际resume原件独立终审](../artifacts/current0047-resume-independent-audit-20261026.json)已通过，SHA`054c287e85d7bee1f9d6340d1319cc4f90d7b5e49fb0ba183dc1f73f6fa20da5`，原`11cce2`与补核`3e1276`均退出0。终审重开659份保存原件，确认父unknown及原14条命令未改；它与上述静态审阅分别记录。原指针／pending身份校验属于封存执行器的运行期断言，终审独立重核现行指针字节和身份，不重建未保存的历史锚点。

6条正常启动／就绪命令均原Popen／held-native退出0；这6个命令句柄及另外5个持有句柄的CloseHandle BOOL全部确认。8份新控制原件的alias／实际路径／打开FD身份、实际字节及正常control目录ACL政策另核，84次只读文件ID查询句柄关闭成功。正常AppData alias读取与此前假路径／假STOP纯测试分开，不修改控制文件ACL。

## 实际HTTP与运行边界

本次收集**33份实际200正文，共2267068字节**：runtime、ready、根HTML及30个资产文件，对应31份构建成员。HTML为1040字节的原dist index，SHA`4457d4755d60212301a9d78c17576409ce4caa9fb68e3374e087c0dd4fbb1bc9`；本次不是密码模式派生HTML。响应头保存为HTTP客户端解析结果，不称网络wire原文。

runtime绑定0047／be5与新实例，ready确认数据库ready且simulation_enabled=false；两轮API probe和Worker ready保持同一身份，Worker presence指向原数据库。恢复前的完整快照中新receipt表仍为空；正常Worker启动后可以继续写入，记录没有声称启动后70表静止，也没有把ready当作一次采集成功。

Root随后另行正常HTTP读取股票资料、股票日线、ETF概况和来源库存，4份200响应合计68344字节；状态／字节数／hash保存在本case的`root-current-business-http.json`，SHA`5e54565f4d252c0a5c0fa94dd34d3287ae511307d5e6572982317591c14801b9`。这组即时业务检查与上述33份正文验收、浏览器界面观察分别记录；本轮未采集浏览器网络正文。

实际浏览器重新加载600519页面，默认3个月显示61条；设置按钮核对显示前后端均0047、API instance为`c074…`、source为be5，见[当前运行设置图](../artifacts/current0047-runtime-settings-20261026.jpg)及[AX文本](../artifacts/current0047-runtime-settings-20261026.ax.txt)。设置图为59330字节JPEG，SHA`90b347974d612c6aa6601b33453b10b7f22255e986e270caa4b970690adfc693`。[市场图](../artifacts/current0047-market-20261026.jpg)为57629字节JPEG，与此前截图字节相同，不能用作本轮视觉改变的证明。

真实模拟、来源用途和导出许可不因切换增加，队列与原业务周期保持。新日历收据的CLI／数据库有限验收见[模块验收](acceptance-calendar-collection-receipts-20261026.md)；旧packet-v1六blockers不自动解除。本次单窗口页面检查不代替0047四宽／完整页面验收，也不证明非空金融、Worker多日稳定或完整T15／T20。
