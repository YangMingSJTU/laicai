# 本机容器基线验收

2026-10-02，T02 容器基线通过。实际构建项目镜像，启动数据库、显式迁移、接口和独立后台进程，并验证重复任务、独立启停及保留数据卷后的完整容器重建。本轮不接真实证券来源，也不是远程部署或 T18 双版本事务验收。

## 隔离与交付

使用独立项目 `laicai-test-container-20261002`、新卷 `laicai-test-container-20261002_postgres-data`、数据库 `laicai_test_container20261002`，页面只绑定 `127.0.0.1:8024`。数据库 5432 没有映射主机端口；应用与后台使用非 root 用户 `laicai`，镜像相同。未连接原 15432/15434 数据库，未重启日常 8000/5173 或只读 8023。

- `Dockerfile` 仅复制后端源码、迁移及必要配置，不带测试目录；`.dockerignore` 排除各级验收产物与额外构建目录。构建上下文 4.48 MB。
- `compose.acceptance.yaml` 提供测试覆盖配置，与本次使用的本机覆盖文件有效配置完全相同；测试服务不设自动重启。
- `backend/tests/accept_container.py` 支持标准输入执行。仅在精确容器、数据库和双开关通过后，向真实队列同事务提交两条相同业务 ID 的健康任务；不会消费任务、删除数据或操作金融账户。
- 辅助脚本拒绝已有业务数据、外来队列任务、陌生回执和未知元数据。允许后台在空库正常建立的两个空预测扫描游标，不放宽其他数据检查。

## 实际结果

| 检查 | 结果 |
| --- | --- |
| 构建与启动 | Python 3.12.15、Node 24.14.0；锁依赖安装、前端生产构建、42 表和 40 个非内部触发器迁移成功；接口及页面 200 |
| 队列与幂等 | 四批共 8 条真实任务全部 `succeeded`；同一业务 ID 始终仅一条回执，首次完成时间不变 |
| 独立启停 | 后台停止时接口重启成功、后两条任务保持 `todo`；后台重新启动后消费。接口停止时后台继续处理下一批任务 |
| 完整重建 | 对本测试项目执行 `down`，未使用 `-v`；新建全部容器后，原卷、集群身份、6 条任务、回执及全部业务计数与重建前完全一致 |
| 重复迁移 | 重建时及之后再次迁移成功；随后第 4 批任务正常消费，金融/研究业务表仍为空 |
| 浏览器 | 2 项通过，3.4 秒，1440×900 / 390×844；市场、策略、模拟导航与原地展开均使用实际容器 API |
| 网络与视觉 | 每视口 12 次 API GET 全 200，无写请求、外部请求或页面/控制台错误；12 张截图全部复核，无横向溢出或明显遮挡 |
| 回归 | 守卫 54 项、镜像准备 50 项、路由 153 项，合并 257 项通过；Ruff、格式及新增浏览器类型检查通过。不是全量后端复跑 |

应用镜像 ID 为 `sha256:149445f709b53426ab5145f08ca7f754b96665ae4a4bd31b9e836a5bdf60865a`，数据库镜像为 `sha256:b0f9560a2de083e2cc7382e75f808c7381a32852a7ec49117deedb300e552b24`。数据库集群身份为 `7691978618797854754`；唯一回执 `59df941f-9d67-4b67-a27b-66c6b4601002` 的时间始终为 `2026-10-02T08:11:35.567069+00:00`。

真实页面截图：[桌面](assets/accepted-container-market-1440.png)、[手机](assets/accepted-container-market-390.png)。没有数据的页面明确显示未接入，不使用价格或持仓夹具兜底。

## 证据与复验

数据库阶段快照保存于 `artifacts/t02-container20261002/`，依次为 `before.json`、`first-consumption.json`、`app-restarted-worker-stopped.json`、`worker-restarted.json`、`api-stopped-worker-processed.json`、`after-recreation.json`、`after-migration.json`、`after-browser.json`。浏览器前后快照精确相同。报告和 12 张截图位于 `frontend/artifacts/t02-container20261002/`；这些本地产物被 Git 忽略，文档精选截图单独保留。

从仓库根目录，先在当前终端设置强随机字母数字 `POSTGRES_PASSWORD` 和 `LAICAI_PORT=8024`，不要把密码写入命令参数、记录或仓库。首次构建与启动：

```powershell
docker compose -p laicai-test-container-20261002 -f compose.yaml -f compose.acceptance.yaml build app
docker compose -p laicai-test-container-20261002 -f compose.yaml -f compose.acceptance.yaml up -d --no-build --wait --wait-timeout 60
Get-Content backend/tests/accept_container.py -Raw | docker exec -i -e LAICAI_CONTAINER_ACCEPTANCE=1 -e LAICAI_E2E_DATABASE_ISOLATED=1 laicai-test-container-20261002-app-1 python - --stage snapshot --expected-jobs 8 --require-succeeded
```

最后一条是已验收库的只读复查；全新项目先用 `--expected-jobs 0`，再明确执行 `--stage enqueue`。不要对保留库重做初始播种或清理；重新全流程验收应换新的项目名及证据目录，避免覆盖本次卷。浏览器配置 `frontend/playwright.container.config.ts` 不启动服务；需 `LAICAI_CONTAINER_LIVE_E2E=1`、`LAICAI_E2E_DATABASE_ISOLATED=1`，并将 `LAICAI_CONTAINER_E2E_AUDIT` 指向实际保存的阶段快照。

## 保留限制

Docker Desktop 的正常重启仍可能复发通信端点故障，见[本机恢复记录](local-docker-recovery-20261002.md)；本次没有重启整个 Docker 主机来掩盖该问题。项目容器可独立重建与宿主软件故障是两项证据。前端主包仍有大于 500 kB 的构建警告，安装时 ESLint 旧版支持告警未隐藏。未提交、推送或部署；真实来源、正式前瞻、认证及服务器恢复仍待后续验收。
