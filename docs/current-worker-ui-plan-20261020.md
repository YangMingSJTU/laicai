# 当前Worker事实同页展示与下载验收方案

## 选择与边界

历史0034的T18D已证明后台能确认订单、处理分红并生成非空估值与比较。本单元T18E在当前0040新建自有TEST实验，把同一条后台链接到正常API路由、当前构建页面和实际HTTP下载；不复用已经清理的旧实验库。预览使用专用lifespan，不代表正常runtime身份或自动监测验收。

比较两种路径：新增专用只读DTO适配器，可强制PG只读，但会绕开正常金融读取链并增加维护面；复用正常API，保留账户读取的 `FOR UPDATE` 锁，用独立GET/HEAD入口、SQL副作用拦截及浏览前后全库指纹约束，能验正常产品链且不改生产核算。采用后者，明确不是PG READ ONLY事务或公开SQL安全沙箱。

## 有限流程

1. 三个显式开关、私有管理URL、当前金融/估值/比较源码清单和空闲8043端口预检；只创建随机 `laicai_test_process_*` 库，正常迁移0040，核对62张表和91项保护。端口被占用即失败，不停止占用者。
2. 复用已验D的 `priced` 输入：明确TEST原始价101、完整行动依据、双方原订单；封存后两次正常Worker运行共享90秒观察预算。保留60秒扫描和15分钟重查，不改时钟或直接刷新报告。
3. Worker全部退出后，封存62张表、结构/91项保护及13个序列状态，核对双方完整金融链和所有报告；生成固定13字段、最多256KiB的UI manifest，绑定构建文件与原报告/导出哈希。
4. 固定当前入口在 `127.0.0.1:8043` 启动一次API，直接保留进程句柄，最多900秒、日志最多1MiB。六项运行开关和独立查询开关关闭，不启动Worker或监听式重载；扫描要求14项v4记录。诊断仅返回七个身份/计数字段，不公开完整manifest。
5. 当前dist同源页面按账户直链进入。四个视口1440/1024/390/305分别核对核心金额、独立基准、分红三阶段、来源及账本原地展开；305是工程窄屏，不冒称真实经典滚动条设备。四个历史缺价点保留空值和曲线断点。
6. 每视口实际下载策略账本JSON/CSV和比较JSON/CSV，逐字节SHA核对。仅同源GET/HEAD、无DTO mock或外部请求。新浏览器输出路径启动前核验绝对归属、无链接且不存在，禁止复用旧输出。
7. 根流程实查截图和页面后写本轮 `STOP` 文件；协调器必须再核四项目全通过、无跳过/重试和四份本次身份/下载证明，诊断写入计数为零。停止API后核全库/序列及金融快照完全不变，最后正常删除仅本轮新库，并独立核清理。

## 执行入口

`backend/.venv/Scripts/python.exe -B backend/tests/current_worker_ui_acceptance.py --once`。

父入口要求 `LAICAI_CURRENT_WORKER_UI_ACCEPTANCE=1`、`LAICAI_CURRENT_WORKER_VALUATION_ACCEPTANCE=1`、`LAICAI_E2E_DATABASE_ISOLATED=1`。私有 `LAICAI_CURRENT_WORKER_UI_TEST_ADMIN_URL` 只允许127.0.0.1:15432/laicai及占位库 `laicai_test_worker_ui_admin`；凭据不写命令、日志或公开manifest。

实际浏览器另需 `LAICAI_CURRENT_WORKER_UI_LIVE_E2E=1`、隔离开关、本轮manifest及新OUTPUT/RESULTS路径，使用 `frontend/playwright.current-worker-ui.config.ts`。普通导入、pytest和 `--help` 不启动这些资源。未知提交/退出/连接结果失败保库，不强制断连、不自动重启。

## 验收状态

历史0034已[实际通过](acceptance-current-worker-ui-20261021.md)，旧五轮失败及修复回归保留，不混计成功。2026年10月23日另一新自有0040实验也已[独立通过](acceptance-current-worker-ui-current-20261023.md)：正常两Worker、当前API路由、四视口／16次实际下载和停止后62表／91保护／13序列及金融指纹一致；343离线通过，资源独立确认清理。日常0033库/API/研究Worker、真实模拟许可和原库保持不动；正常runtime身份、自动监测、多日、拆股、恢复后持续Worker和整个T18仍单独待验。
