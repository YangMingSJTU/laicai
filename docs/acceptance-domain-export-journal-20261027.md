# 三类导出的本机记录：有限验收

## 当前结论

正常服务链路与原件／视觉独审通过。新增预测、账户账本、比较报告的导出准备记录；回测沿用首版验收及本次兼容回归。没有新增迁移，仍为 `0050_sensitive_access`；默认关闭，不切换日常服务，不勾完整敏感覆盖、P0、T19／T20或多日运行。

原权限、事务、行锁及 JSON／CSV 字节保持；本机记录不向来源 PG 增加审计 DML。预测、账本、比较原读取包含行锁，不能据此称为 SQL READ ONLY 或物理零写入。页面区分服务端准备、登记确认与发起下载，均不证明用户保存到磁盘。

## 正常链路与实际原件

Root `8f6d0c`／session `39138`，原终端 `a9ea77` **退出0**。新案例为 `.local/test-domain-export-normal-f9625369572d4a1fb7b8d20c9d3d1075`；原 `receipt.json` 为 `passed_candidate`，SHA `9af474e27c58c0effa1be112fe85d63ee684b915c8e50a7651312f4bbd565d80`，没有 unknown 文件。

- 输入：[r6封存](../artifacts/domain-export-normal-inputs-20261027-r6.json)，SHA `fa989c4dd658cb969e51e60f9abbf38cf5f3fd01281b8fd87ab779d190e71607`；父执行器 SHA `c4b2e12d2e831f640fcf20d2bed1ddf4ba3ceb5d6669a4a7ad3a9dc49d4e66e4`。1929个源码／定义成员、38个构建成员、6个工具运行前后核验。
- 全新随机、标记、身份核验的 TEST 库正常迁移。程序调用原策略／预测／开户服务，第一事务提交后等待原两分钟 TEST session 实际收盘，再在第二事务生成估值、比较并停止可见账户。实际 anchor 为 `06:05:08.522845Z`，close 为 `06:07:08.522845Z`，未改时钟。
- 20→21条合成输入形成非空 backfill 预测和一次实际评估；账本有2条事实，比较有2个可比点。该比较在账户停止后的界面中明确作为历史固定报告选择，不冒充当前结果。发布、开户、估值及比较均为程序调用／手动刷新，不是 HTTP 创建、正式预测或 Worker 投递；没有成交、分红或真实金融用途结论。
- 父流程实际 HTTP 取得三类各 JSON／CSV，共6份；先保存实际正文和响应头，再断言状态、原格式、文件名、身份及登记。基线之后共9份完整目录指纹，74表／123保护／15序列及全部15个序列状态无审计差量。
- 正常 API 使用28065，认证、采集、监视关闭，无 Worker。7个父命令原 Popen／所持原生句柄退出均为0；正常 API 生命周期退出、PG smart stop、所属连接与端口退出分别核验。原生 Close BOOL 单列；数据保留。

## 页面、文件与登记

四个新上下文实际内容宽1440／1024／390／320。每宽先读取新的 backfill 上下文并导出预测，再在同页导出账本、明确选择历史比较并导出，最后显式读取一次本机记录。没有假响应、host轮询、写请求或 Service Worker。

保存204份实际浏览器响应正文、24份实际下载、38份父流程实际资产及11张PNG。四个预测 context／as_of 来自各自实际页面，不拿父流程旧 context 当预期。8个独立文档身份、实际内容／操作几何及至少44px控件分别检查。浏览器约20.93秒，原UI6秒、浏览器95＋5秒、父流程900秒均未增加。

完整本机根包含63个文件、31组记录：启动配置1、父导出6、浏览器导出24。四次完整成员数13／19／25／31，分别展示最近13／19／20／20条，三类详情均同页展开。实际文件与 typed对象、上下文、完整字节数和 SHA 逐项绑定；原 context token 不写入 journal。CSV下载保留原BOM；Playwright协议正文省略BOM的情况单独标明，不冒充原始网络字节。

## 独审与回归

[正常原件独审](../artifacts/domain-export-normal-independent-originals-r6-20261027.json)：原 `7b0e69` 退出0，2475个引用；SHA `c358d5dcb37a7326cfc08f81b0efc3a11dcd72ad5bd6c2b22c2ad739df40140e`。来源／构建／工具、9目录、全部序列状态、完整根、文件绑定及正常收尾均核。独审脚本首轮误把同前缀普通文件当浏览器目录，保留红结果和前像后，仅修正唯一严格目录选择并通过7项纯检查。

[独立绑定补核](../artifacts/domain-export-normal-independent-bindings-r6-20261027.json)：原 `f15166` 退出0，SHA `57ee99991db5b36f5edfecf0731da0394a34b77e5d41aa69c4b7f9d5e2f05426`；显式输入、runtime与31条context、114次真实收盘等待观察、原生身份及四个旧unknown保持分别核验。六份冻结金融源字节未变。Root另实际查看本轮桌面比较下载与320px预测下载原图。

[浏览器原件独审](../artifacts/domain-export-browser-independent-originals-r6-20261027.json)与[视觉独审](../artifacts/domain-export-browser-independent-visual-r6-20261027.json)：实际 `3616f7` 退出0；SHA分别为 `c7c7a817e9e2c4b5f886fc3dd8785ba03bf69df499efbfab44cdd32f16ce7d28`、`a15cdd0276996e9d2a266471bf58ddb5baa7915f1a887efcf68c51741e1e6271`。204正文／24下载／38资产、4个独立新预测context、8文档、完整根与24次纯适配重核通过。11张新原图逐张查看无阻断缺陷；四宽分别810／1092／1117／1117个实际矩形、最小操作44px，无横向溢出。4张超长全页图在查看器中缩至2048高，仅作整体视觉观察，细字与边界由原几何数据补核。

[普通回归汇总](../artifacts/domain-export-regression-20261027.json)：非集成后端27453通过／6条件跳过／1536未选中；前端9544通过／26条件跳过。类型、lint、格式和[独立生产构建](../artifacts/domain-export-build-20261027-r1.json)通过，未覆盖日常静态目录。后端全量早于种子专用注册槽名称修正，另有最终87项针对检查；全量测试未采集起止源码双封存，不冒充此种证明。普通回归、离线原件重放和正常服务证据分别保存。

未采集74表原始行文本及完整SQL schema数组，不能声称从原行独立重算全部哈希；实际保留完整目录指纹、保护定义和序列状态。源码／工具哈希不是签名或权限凭证。没有每个进程的完整模块转储、满1000次容量现场、真实来源、Worker、备份恢复或多日证明。

交付说明在原运行后更新。原字节保存在 `artifacts/domain-export-final-documentation-preimages-20261027/manifest.json`；封存成员中仅README变化，原README前像精确匹配r6输入，其余1928项及构建／工具保持。浏览器独审首次 `f9d0d4` 因该事后README差异拒绝，红结果保留，后续仅按精确原前像明确补核，不把新文档冒充旧输入。[最终交付核对](../artifacts/domain-export-documentation-handoff-20261027.json)单列此变化。

## 原失败分别保留

| 案例 | 原终端 | 事实及独立收尾 |
| --- | --- | --- |
| `1969e340…` | `b218db`／1 | 验收脚本迁移模块名错误；PG单独smart停止 `9026e9`／0，原PG Popen仍不可用 |
| `89d8a1a2…` | `e71840`／1 | 驱动未选择历史比较；API正常stop原件已确认，独立PG停止 `664ed4`／0；中间stop脚本 `e5260d`／1及其未持久的held／BOOL仍未知 |
| `4bcf66d6…` | `be7364`／1 | 四宽24下载已发生，父汇总误解析响应头；独立API／PG正常停止 `f13101`／0，原Popen仍不可用 |
| `d8171583…` | `84de57`／1 | 全部7命令原双退出0，最后收据自检误比较tuple／list；已写candidate收据不能盖过原terminal1及unknown，无需另行停止 |

另一次封存在启动资源前因构建摘要抄录错误失败。上述执行器／输入／收据前像均保留；后来的离线重放或新通过案例不重标旧结果。见[前两未知](../artifacts/domain-export-two-unknown-independent-retention-20261027.json)、[第三未知](../artifacts/domain-export-third-unknown-independent-retention-20261027.json)、[第四未知正常尾部](../artifacts/domain-export-fourth-unknown-normal-tail-independent-20261027.json)。

自动计划实际运行、私有候选数据包CLI、外部配置编辑、口令轮换和Worker控制继续独立待办；本次导出登记不扩展任何金融许可。
