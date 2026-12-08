# ETF 官方分配资料：模块验收

日期：2026-10-11。交付范围是实际官方公告、不可变存储和原页展示，不是完整个股资料、正式模拟或全部 PRD。

## 实现与设计取舍

选择官方后台低频采集加本地不可变快照，不在页面请求中访问上交所，不增加新服务。正常迁移 `0027_fund_distributions` 接在 `0026` 后；保留原行情、策略与财务历史。`LAICAI_FUND_DISTRIBUTIONS_ENABLED` 默认关闭，成功 12 小时、失败 15 分钟退避，采集单独加锁。

完整批次与成功元数据同事务提交；失败保留旧快照，固定快照游标不会串批次。下载及 PDF 解析在一个清洁环境子进程内完成，外父硬限时 65 秒；解析前限制大小/解压/页树，解析后复核内部截止时间，不生成可残留的 PDF 孙进程。HTTP 只读查询；元数据刷新不清除独立能力。展示权限撤回后后端返回 403、前端隐藏旧缓存；503/断网则保留可信数据并提示。

金额、除息日和公告数直接可见，登记日、公告派息日、文件/快照指纹及检索范围原地展开。资料没有行情时也可独立展示；超过 36 小时明确陈旧。没有新增详情路由，不把 ETF 每份金额套成股票每股指标。

## 实际来源与隔离数据

从保留的 T12 真实行情备份恢复到全新 `laicai_test_fund_distributions_live20261011`，显式升级 `0027`，保留 183 条真实 ETF 日线及两条原注册策略观察。全量自动化另用 `laicai_test_distributions_limits20261011`，不把未来测试时钟或合成价格写入真实展示库。

有限采集实际取得 2026-01-05～10-10 的 16 条官方检索公告、1 条现金分配：每份 0.123 元，登记日 01-16、除息日 01-19、公告派息日 01-27。原 PDF 下载、渲染及金额/日期人工核对完成，详细依据见[来源审核](sse-distributions-source-review-20261011.md)。再次有限命令返回 `not_due`，无重复发布；未启动 Worker。

整批收取完成于 `2026-10-11T13:50:19.183754Z`，快照 `d76c9fded81a89d69c159dac6d459440badebb4cf00d504bad20bbed0aeb0dad`。采集只改变分配表、身份的分配展示能力和对应平台元数据；其他 41 表及结构与采集前指纹一致。浏览器前后只读复核再次通过，金融 provider/审批注册表仍为空。

## 验证记录

- 后端专项：292 通过，包含 11 个实际 PostgreSQL 存储/事务案例；隔离库中覆盖幂等、不可变、回滚、撤回权限、旧游标、SELECT-only 及采集成功元数据原子性。报告 `artifacts/fund-distributions-backend-focused-final-20261011.xml`。
- 最终后端非 Worker 全量：4585 通过、6 个明确 live opt-in 跳过、4 个 Worker 案例排除，311.84 秒；报告 `artifacts/fund-distributions-backend-accepted-worker-free-20261011.xml`。该轮包含最终单进程 PDF 超时修补及缺表健康检查回归。此前 4557 项报告单独保留，不与本轮相加。
- PDF 隔离修补专项：27 通过，与原采集测试合计 89 通过，包含生产整链仅一次 spawn、无孙进程、实际坏 PDF 拒绝、配置先于解码和解析/发布前截止。原官方 PDF 经当前 inline 路径再次解析，金额/日期一致；同时修复 health 必查新分配表并补缺表回归。报告 `artifacts/sse-source-and-isolation-20261011.xml`。
- 前端：44 文件、1212 通过（本单元新增 90），TypeScript、ESLint、Prettier、生产构建通过。最终来源名称校准为“上海证券交易所”，报告 `artifacts/fund-distributions-frontend-source-label-20261011.xml`；最终入口 `index-Dpcpsi9B.js` / `index-Cv4-o7kg.css`，JS SHA-256 `2c3480d541e09fa8532057977be702400fc889198bb9ab6d6dd944b2273448dd`。
- 常规浏览器：79 通过、94 个 opt-in 跳过，47.4 秒。配置 `playwright.existing-preview.config.ts` 不含 webServer，仅复用已有 5173；原 PID 31484 前后不变，没有启动 live/Worker 案例。
- 真实只读浏览器：1440×900、1024×768、390×844 共 3 通过；核对实际报价、公告金额/日期/哈希、固定快照、全同源 GET、无横向溢出及读前后 DTO 一致。仅重启本轮自己拥有的 8035 API 到最终代码后，用最终前端再次 3 通过（3.9 秒）。6 张核心/展开截图由实施逐张查看、主线程复核。输出 `artifacts/fund-distributions-readonly-20261011`。
- Ruff/格式与 `git diff --check` 通过。上游 Starlette/httpx/AnyIO 弃用警告及已有主包大于 500 kB 提示保留，不宣称性能验收完成。

![收益分配摘要](assets/fund-distributions-core-1440.png)

核心金额与日期先展示；检索限制直接提示，未证完整历史时不虚构 TTM。

![手机同页展开公告依据](assets/fund-distributions-source-390.png)

登记/派息日、收取时点和文件指纹同页展开，手机自然换行。

## 实际备份恢复

使用 PostgreSQL 17.11 `pg_dump -Fc`，恢复到全新 `laicai_test_fund_distributions_restore20261011`，拒绝覆盖既有目标/产物，不使用 `--clean` 或禁用触发器。44 表行内容、列/约束/索引/函数/序列及 43 个触发器定义与源库一致；额外核对双库 43 触发器全部正常启用，实际分配 DTO 完全一致。随后源库保留基线审计仍通过。

备份 `artifacts/fund-distributions-20261011.dump`：275322 字节，SHA-256 `ae537a1bf6ae542e0ce61b54ca9a446cfda15bcfd086281ad78fe1a71fc4a820`。摘要 `artifacts/fund-distributions-restore-20261011.json`，源库、恢复库及备份均保留。此项不是个人业务库升级或服务器灾备验收。

## 当前入口与未完成范围

只读预览：`http://127.0.0.1:8035/?page=market`，工厂 `accept_fund_distributions:create_preview`，强制本机/精确隔离库/GET-only 与两采集开关关闭。运行真实只读浏览器须先构建页面并自行准备该只读 API，设置 `LAICAI_DISTRIBUTIONS_LIVE_E2E=1`、`LAICAI_E2E_DATABASE_ISOLATED=1` 及指向上述精确库的 `LAICAI_DISTRIBUTIONS_DATABASE_URL`，在 `frontend/` 运行 `npx playwright test --config=playwright.distributions-readonly.config.ts`。套件不启动服务、播种、迁移或 Worker。

新增固定 PDF 依赖改变全锁文件金融环境指纹；旧 8034 TEST 账户接线验收仍是历史事实，不改旧绑定，不继续称其为当前金融预览。日常 8000/5173、日常 Worker 和原业务库均未切换。

已检索公告不证明完整历史、无漏事件、实际支付或行动覆盖；TTM/分配率保持 null。该模块不注册金融用途许可，不授予预测/模拟权限。基金规模/费率、个股资料、当前金融环境的新隔离接线验收、真实开盘和完整公司行动/规则、日常持续后台、完整 PRD 及安全恢复仍待完成；T15、T16、T18、T19、T24 总项不勾选。
