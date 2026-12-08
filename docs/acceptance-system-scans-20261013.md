# 独立后台扫描状态验收

日期：2026-10-13（Asia/Shanghai）。范围：PRD MKT-07、14.5 及 T19 的两项后台扫描状态，不是完整系统健康、持续 Worker 或恢复历史验收。

## 实现与边界

新增独立只读 `GET /api/v1/system/scans?scope=real|fixture`。行情采集和注册观察各自读取固定键，快照内采服务 UTC；近期、超时、缺失、异常、明确关闭分别展示。TEST 范围不调度、不读取真实范围的心跳。三个新后端模块及主路由接线不新增迁移、修改金融冻结源码或依赖。

扫描状态不进入任务提醒计数/分页指纹，不因自然变旧或收到新扫描使任务分页冲突。180 秒含边界；缓存最多 60 秒且不能越过近期扫描阈值。前端扣请求耗时、单调计时失效，失败/过期撤回旧近期状态；即使任务数零也提示待核对。更多说明原页展开，不增一级导航或二级页。

元数据只有最新值，不能证明中断与恢复时间。近期扫描不等于任务消费成功、实际进程在线或整个系统健康；不伪造 recovered 提醒、恢复计数或历史证据。

## 已验证

- 新增后端 74 项；与原提醒/API/健康回归共 **306 通过**，3.17 秒，`artifacts/system-scans-backend-verified-20261013.xml`。覆盖 180 秒微秒边界、坏值/未来时间、关闭采集、范围隔离、严格 DTO、重复/未知查询及静态脱敏错误。
- 保留 TEST 专库真实 PostgreSQL + 进程内 HTTP **1 项通过**，2.06 秒，`artifacts/system-scans-readonly-pg-20261013.xml`。两个真实范围元数据 SELECT 均为 RR/READ ONLY，无行锁；TEST 范围不查询扫描元数据。45 表原指纹、原基线文件及四份金融导出逐字节保持，不播种、不迁移、不启动 Worker。这不是浏览器或持续进程验收。
- 日常原库的独立本机 API 8001 实际启动、ready 及新接口通过：真实范围分别为 `late` / `missing`，最后行情扫描 `2026-10-12T07:20:26.295054Z`；TEST 两项 `not_scheduled` 且时间为 null。只调用 GET，无来源联网或金融 provider。临时实际进程 14100 / 启动父进程 24292，创建时间 10-13 05:07:58 UTC；已精确核实后停止，仅保留日志 `artifacts/scan-api-readiness-8001-20261013-050758.{stdout,stderr}.log`。
- 新增前端 79 项，连原组件专项 100 项通过；最终全量 **1,570 / 52 文件通过**，17.55 秒，`artifacts/system-scans-frontend-accepted-20261013.xml`。覆盖初次悬挂、微秒截止、请求耗时、单调计时、缓存失效、旧范围取消、404 局部失败，以及扫描刷新不改变已追加任务页。真实缓存快照关闭了 render→订阅跨截止竞态，直通控制台 spy 先复现 React 警告再验证消失，不吞警告或禁 lint。
- 现有 5173 前端上的严格 GET 路由夹具浏览器 **12 项通过**，15.6 秒，`artifacts/system-scans-browser-accepted-20261013.xml`。覆盖三视口顶栏/同页扫描块、零任务但超时、后续新扫描不生成恢复记录、503 不阻断导航、过期撤回及原任务分页/恢复断言；不启动服务、访问真实 API 或数据库。
- 新增全局扫描读取后，原图表故障浏览器 **6 项复验通过**，10.7 秒，`artifacts/system-scans-chart-regression-20261013.xml`；扫描 GET 显式夹具 503，网络白名单仍拒绝其它请求，不会落到日常 API。该套件更新的 12 张图表故障/恢复截图也逐一检查，新增顶栏未遮挡可见核心，未把视口外内容概称为截图覆盖。
- 生产构建通过；入口 `index-C5MlB_Ko.js` SHA-256 `555d5de6800880d1dd066ee705e053de2de39d513b54090575de7e30f542568f`，CSS `index-DXH8bKe6.css` SHA-256 `2aece542744c33ff33a524e0e1d80499feaccccde6bfe50fce340b417a003dec`。入口 668.45 kB / gzip 194.13 kB，仍有超过 500 kB 的构建提示，不据此宣称性能目标通过。Ruff、全前端 ESLint / `format:check` 及专用浏览器文件格式检查通过。

## 诊断及截图范围

首次全量与构建并行时 1,567 通过、3 项分类测试超时/后继失败，单独原 7 项通过；随后全量 1,569 通过、1 项旧图表测试暴露“图表外框出现即假定异步 renderer 已初始化”的竞态。修正为等待实际实例/观察器就绪，并验证重试后真实新实例完成绘图；未延长超时、放宽断言或修改图表业务源码。原 18 项图表专项及最终全量通过，原失败 XML 保留，不把失败运行当验收通过。

首次浏览器 11 通过、1 失败，原因是新真实查询模式的导航检查缺少策略模板/草稿 GET 夹具。白名单正确拦截，未访问真实 API；补齐三个精确只读策略路径及明确测试响应后，最终 12 项通过。没有移除网络保护或增加写请求。

三视口共 12 张新截图实际检查通过：顶栏、两扫描块、TEST 标记、任务概要/筛选及移动排列没有溢出或遮挡。任务图仅展示恢复统计/标签，具体恢复时点与依据以浏览器功能断言验证，不宣称这些截图覆盖了恢复详情的视觉验收。以下是零任务仍提示超时的六张；其余为同目录 `system-scans-{width}-tasks.png` 和 `system-scans-{width}-tasks-expanded.png`。

| 视口 | 顶部提示 | 同页扫描展开 |
| --- | --- | --- |
| 1440 | [截图](assets/system-scans-1440-overdue-top.png) | [截图](assets/system-scans-1440-overdue-expanded.png) |
| 1024 | [截图](assets/system-scans-1024-overdue-top.png) | [截图](assets/system-scans-1024-overdue-expanded.png) |
| 390 | [截图](assets/system-scans-390-overdue-top.png) | [截图](assets/system-scans-390-overdue-expanded.png) |

复验在已有前端时，从 `frontend/` 执行 `npx playwright test --config=playwright.system-scans.config.ts`；图表配置为 `playwright.system-scans-charts.config.ts`。两者没有 webServer、播种、数据库连接或 Worker 钩子。

## 日常装载与剩余任务

新代码临时启动验证后，更新 8000 的命令被执行策略拒绝，**整条调用未执行**。原 API PID 49356 仍 ready，未停止；未改代理或更换启动工具绕过。该旧进程尚未装载 scans，客户端明确显示“当前服务尚未提供扫描状态”，不补假健康数据。临时 8001 已清理，不作为替代日常入口。

Worker 仍为 0，未再次尝试启动；此前停写备份、0028 升级与原数据保留证据仍见[日常切换记录](local-daily-service-upgrade-20261011.md)。新接口装载、唯一持续研究 Worker 恢复、两个心跳推进、真实正式窗口、多日运行及完整站内异常/恢复仍待验。真实预测/模拟、新资料采集和公网部署均不开放。

2026-10-16 后续[订单确认提醒单元](acceptance-confirmation-alerts-20261016.md)已加入独立待证据计数，并对本节原提醒/扫描浏览器 12 项复验通过；本页旧日期报告不替换。日常旧进程和 Worker 阻断仍在，最新只读状态及新报告见后续记录。
