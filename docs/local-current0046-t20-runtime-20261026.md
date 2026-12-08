# 当前0046恢复预览版本：本机运行增量

2026-10-26 01:48（UTC 10-25 17:48），本机应用已正常切换到包含恢复副本只读预览的源码与构建。原48344→4e6604运行器退出0，[原终态](../.local/current-20261025-71267d8631e04352bff09962033d3ae5/current0046-t20-cutover-v2-100a10ebd78e4b83a1323eb29b9aea08/status.json)为`active`。本次结构仍为`0046_forward_simulation`，没有执行迁移，没有更换当前个人数据库或PG实例。

## 实际运行身份与切换

| 项目 | 本次已核结果 |
| --- | --- |
| API／页面 | `http://127.0.0.1:8000/?page=market`；实例`340a296d-3cd2-4b28-96aa-5a714a1b7fc0` |
| Worker | 实例`eedd3413-c7e3-4666-b6c5-feecdaabff58`；`research_only=true`，仅platform／research队列 |
| 加载源码／构建 | `e6333708…`；v4构建31文件，已离线替换正常静态目录 |
| PostgreSQL | 原PID24412、端口15433；原六项数据库身份保持 |
| 指针 | 原私有`active-runtime.json`最后替换，内容与本次`next-active-runtime.json`一致 |

原API与Worker均使用原控制目录合作停止，各自原server／worker和launcher双native退出均为`[0,0]`。正常PS入口随后启动当前版本，API及Worker各两次ready／probe一致；12条原命令的进程与native退出均0。验收助手记录的21次native关闭均得到实际BOOL成功并清除持有句柄，全部收尾完成后才记录`active`。没有强杀或自动回滚。

原配置与金融门槛保持：真实账户创建仍关闭，simulation capability仍disabled，未加入真实金融来源或批准项。本次继续使用原个人库；先前[f81/v8切换](local-forward-v8-runtime-20261025.md)保留为历史记录，不重写其来源或结论。

[最终独立切换／HTTP审查](../artifacts/current0046-cutover-independent-audit-final-ec8bae07fcb146079d978447ff1539ec.json)原8a3753退出0，逐项重开命令、BOOL关闭、备份、停写快照、指针／ready和实际HTTP原件。402项源码与e633绑定本次发布指针前的最后source gate及17:48:19原终态；之后的工作树改动不追认为本次已加载或已验收代码，先前审查截点也保留原件。

## 停写备份与数据边界

正常停旧服务后，私有custom备份实际为3,228,726字节，SHA256为`278cc61428cf44ff38bccc8dc23f1098d2943f82f9613c1895b32c4f87f21ee8`，见[备份原记录](../.local/current-20261025-71267d8631e04352bff09962033d3ae5/current0046-t20-cutover-v2-100a10ebd78e4b83a1323eb29b9aea08/backup.json)。仅用`pg_restore --list`核对TOC，`restore_tested=false`；没有将本次个人备份实际恢复到另一个库。

停止后、备份后、静态目录替换后的三份完整快照逐对象相等，覆盖69表、106保护和13序列。新Worker启动后允许原正常研究任务更新运维／研究状态，不能把启动后的库称为全库不变；其金融cap完整字典与停写截点一致。独立TEST恢复的有限证明见[模块验收](acceptance-restore-preview-20261025.md)，不替代本次个人备份的恢复演练。

## 正常HTTP与实际页面

[当前HTTP原回执](../artifacts/current0046-t20-current-http-23a0c13e8faf45b09bbb47a10f9a5690/receipt.json)为`passed`；原65eb8f退出0。37份实际正文共2,334,225字节，均200：6份API、1份HTML、30份构建资产响应；31项构建清单与实际资产分别核对。runtime绑定上述新API、0046与e633源码；股票profile／daily／cash分别为v3／v1／v1合同，真实创建开关仍false。

Root通过新可见浏览器页实际打开市场，600519资料及日线处于ready，见[原市场JPEG截图](../artifacts/current0046-t20-market-20261026.jpg)。原字节为JPEG，旧误名`.png`原件保留；它不计入独立TEST链的12张Playwright PNG。这次是当前页面的有限查看，不是本机四宽、账户成交后UI或新来源采集证明。

## 仍未覆盖

本次是同结构的正常本机源码／资产切换，没有开启恢复后Worker接管、真实金融模拟、部署或跨日／多日验收。个人备份只有TOC验证；完整T20仍包括独立认证配置恢复、TLS／部署及凭据等剩余范围。旧unknown、后续独立停止和此前有限模块结论保持原件。
