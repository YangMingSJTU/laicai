# 当前 0047 非空金额展示有限验收

## 结论与范围

**独立 API/UI 子验收、16 张截图人工视觉复核及保存原件独审均通过。** Root 原父 runner `49258 → 41333d` 退出 0；保存结果为 `finite_retained_current47_amount_api_ui_verified`。本轮引用另存 v4 的两次 Worker 原件，**不是一次完整 Worker→API→四宽的 120 秒父流程通过**。

本次结果：[readback-f417…/result.json](../.local/test-current47-worker-amounts-928310b602f441bab1e90c470d71ef3b/readback-f417618e841f494c8475870e76d1e836/result.json)，SHA `a6c1a6fa69b71fbc875411230c226c789ee71b1aa195af0f216637be2b925ecf`；实际窗口为 **2026-10-26 01:41:42.826636—01:43:31.255722 UTC**。它保持 `worker_started=false`、`financial_write_requested=false`、`real_source=false`、`daily=false`；目标数据保留，未删除数据库。

## 分开的 Worker 与 API/UI 证据

- **Worker 原件**来自拥有的 retained TEST 库 `laicai_test_process_928310b602f441bab1e90c470d71ef3b`。两次正常 Worker 的原 Popen/native 退出均为 `[0,0]`，七类 cleanup 确认，重启未增加财务事实。见 [v4 保存原件独审](../artifacts/current47-worker-amounts-v4-saved-independent-audit-de45426da13a4d40a49381cb00ccc953.json)，SHA `f0d045db4ec06ba22981e0f0ad67176c61de9af3fb2a21045bde93c15bf86088`。**v4 父结果仍 unknown**。
- **新 API/UI 子验收**只重新启动这个确切拥有身份的 TEST PostgreSQL，再运行普通 `laicai.server` 及其正常 lifespan，API 使用 `28060`，PG 使用 `15432`。没有 Worker、迁移、业务写入、provider 注入或自定义 API lifespan；本轮不执行 PowerShell 启停脚本。新 PG 出生记录和新 API runtime instance 不能补作旧进程退出。

后台生产源仍为 `7a0e47d2b95b4a0d46b210deb4d015b593571bb311034af47806b95f52d58c1b`，新前端构建单独封存。先后以 RR/READ ONLY 核原六身份、数学原件及完整 `70 表 / 108 保护 / 13 序列`；3 份实际 catalog snapshot 均等于原停止基线，2 次数学重开均等于原件。6 条命令 Popen/native 均 `[0,0]`，Node 原 runner/native 均为 0 且自然后代 cleanup 确认；正常 API STOP/lifespan/pool、PG smart-stop 分别确认。独审重开 1,609 份稳定原件，核 8 次进程句柄 BOOL、122 次控制文件句柄 BOOL 及 12 次控制原件读取；23 份 v4 原锚点及其 unknown 状态保持不变。

## 固定金额与页面内容

| 项目 | 策略账户 | 独立基准 |
| --- | ---: | ---: |
| 原成交股数 / 原成交价 | 300 / 100 | 900 / 100 |
| 估值价 | 101 | 101 |
| 手续费 | 30 | 90 |
| 净现金分红 | 270 | 810 |
| 最终现金 | 70,240 | 10,720 |
| 最终权益 | 100,540 | 101,620 |
| 期末 NAV | 1.0054 | 1.0162 |

策略原成本 30,030、持仓市值 30,300、冻结现金 0 均完整展示；收益分别 +0.54% / +1.62%，超额为 −1.08 个百分点。固定比较仍为 **6 点、其中 4 点缺值**：显眼显示不完整提示，图表不跨缺值连线，逐点卡片保留原缺失值和原因，没有补造完整收益曲线。

核心金额留在显眼区域；分红阶段、费用、订单、估值来源、账本和原始标识在同页向下滚动或展开。“查看策略”只核原绑定跳转协议。人工复核未发现遮挡金额、标签重叠或阻断阅读的问题；320 宽度的长机器码/hash 会自然跨行，仍属次要可读性优化项。

## 四宽、原正文和下载

新浏览器 context 的实际 `documentElement.clientWidth` 为 **1440 / 1024 / 390 / 320**，serviceWorkers 被阻止。分别保存 outer/inner/client；只允许在原 6 秒内依据实测滚动条占位调整一次 viewport，不把 305 或 PNG 外宽冒称为 320。

实际 document、API 和请求到的 JS/CSS 均保留响应头与实际正文；缺正文、未知请求或失败请求拒绝成功。独立 normal TCP 共 14 份正文、122,849 字节，含 **7 份 JSON / 4 份导出参考**。浏览器实际保存 **136 份正文、7,694,100 字节、272 份请求/响应头文件及 4 份 document**。**磁盘 inventory 为 31 个资产，浏览器实际请求并采集正文的不同资产子集为 12 个**，二者分别统计。

每宽完成策略/比较 JSON/CSV 四次原生下载，共 **16 份**，逐字对正常 TCP 原件。其中 8 份 JSON 的 CDP 正文精确相同，8 份 CSV 的实际 CDP 正文不含下载原有的 BOM，按该已标注表示精确核对，不补字节、不替代缺失正文。每宽 `normal-core / baseline / comparison / expanded` 四张原 PNG，共 **16 张**。完整金额单行、正文 Range、同页展开、横滚表格逐格可读性及适用控件 44px/实际中心命中均保留原断言。

决策 fresh first-page context 采用闭合 13 字段、canonical base64url/JSON，绑定自己的账户、binding、四水位、limit10 和 checked_at；只允许自身 `as_of` 随本次读取变化，其余 context/DTO 及 cursor 仍精确比较。浏览器保持 **100 秒总预算 / 6 秒 UI**，外层进程执行边界另为 120 秒；本次没有借用 Worker 的窗口或提高失败后的 deadline。

## 六个 44px 控件的修复与验证

首次独立 API/UI 子运行的旧 [unknown-result](../.local/test-current47-worker-amounts-928310b602f441bab1e90c470d71ef3b/readback-f7166ba20078400ba527f9bc8dfa0ef4/unknown-result.json) 保留。实际正文采集后，JS v2 第 541 行正确发现桌面两组 JSON/CSV 导出及“刷新估值报告”“刷新公司行动”只有 32px。修复只在 [accounts.css](../frontend/src/execution/accounts.css) 增加四个账户页限定选择器，六个目标至少 44px；未放宽 JS 或把无关紧凑控件全局放大。

[独立构建封存记录](../artifacts/current47-amount-control-fix-v1-build-20261026.json)，SHA `45b5b5fea7f8e2119d1948d952e68ac7d21a0ab7eaefc8ec422b9d9ee4783e3b`：

- 修复前：原 `b15a73 exit1`，1440/1024 两项精确复现 32<44；390/320 两项通过，不是 setup 失败。
- 修复后：原 `b4d08d exit0`，四宽全部通过，检查六控件实际命中、展开金额及桌面范围 presets 仍为 32px。
- 106 项相关组件测试、TypeScript 检查与新 Vite 构建均退出 0，原超时和断言未改。
- 新构建为 `.local/current47-amount-control-fix-v1-dist-20261026`；封存 **582 个前端源/config/lock 文件、31 个新资产**。生产源只改 `accounts.css`，其余源 digest 前后相等；旧 `frontend/dist` 31 个文件哈希保持不变，日常构建未覆盖。

## 人工复核与独立审计

| 范围 | 已保存复核 |
| --- | --- |
| Desktop 4 张及展开图分区 | [Root 记录](../artifacts/current47-retained-amount-ui-root-desktop-visual-review-20261026.json)，SHA `5628bd5e7db7d0e17adfbc195bc07ae2a5afa9018006794d5526c5ab8a0ad4df` |
| Tablet 4 张 | [A 记录](../artifacts/current47-amount-ui-tablet-visual-review-e71fea4fa25f4309ba085f9734273123.json)，SHA `2bcbc7249677ea780869b1a4b73a9660caab7444f5df7f6ba484cb4d9e6c662f` |
| Mobile / narrow-320 8 张 | [C 记录](../artifacts/current47-amount-ui-mobile-visual-review-20261026.json)，SHA `22be0cd074064d084e89f8372733c9c1a4dcdc6b0cc46361b40dd7ccc99751c7` |
| 完整保存原件、native 退出与 cleanup 独审 | [D 最终实际独审](../artifacts/current47-retained-amount-ui-v3-independent-actual-audit-20261026.json)，SHA `da526596d92b98e6adec93e11cf9c86cb5b5e9d66a9904ce77566f40cca17be9`；原 `7b228a / session74427 → 64a4a1 EXIT0` |

展开长图的整体视图与供可读检查的无损裁片分开记录；裁片不是新截图或正文证据，也未据缩略图人工转录每个长 hash。

独审脚本早先的 `ec65cb`（编码比较假设）和 `712aeb`（相对路径传入绝对路径 reader）失败原件另保；最终审计未改标它们，二者不计为产品运行或旧父流程通过。

## 旧结果和剩余范围

[五次原尝试索引](../artifacts/current47-worker-amounts-prior-five-attempts-20261026.json)，SHA `b19b56f930d4dcae87b32e38b20e48d98512f0b418344b1184b3672c1e8540fb`，全部保持 unknown。v1–v3 使用原 90 秒合同；v4/v5 为新封存的 120 秒合同，不是 SLA。v4 的旧 context 断言失败及独立正常停止保持分开；v5 原终态 `90c1e7 exit3`，Worker2 STOP 剩余约 1.765 秒时超时，stderr stopped 事件不能证明原 Worker/launcher native 退出。[v5 保存时序诊断](../artifacts/current47-worker-amounts-v5-saved-timing-diagnosis-0feca4c6b9ef43b08a3349154c4b7465.json) 保留，未提高 deadline 或追认原结果。

本次只能结论为“**独立 API/UI 子验收通过，引用另存 v4 Worker 证明**”。不证明一次完整 120 秒父链、公开 v8 创建、真实金融/provider 许可、完整无缺值比较、日常切换、跨日稳定、全队列或全部 T18/T19/T20。
