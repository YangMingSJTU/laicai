# 免费公开看盘部署

产品页面不设登录。前端由 GitHub Pages 提供，本机单独运行只读 API，Tailscale Funnel 提供 HTTPS 外网地址。本机完整应用负责规则编辑和五分钟采集。

2026-11-24 首次发布：[打开来财](https://yangmingsjtu.github.io/laicai/)。2026-12-07 已新增独立只读桥，把本机保存的真实监控结果接入同一个共享免登录页面；原采集后台继续运行。实际外网 HTTPS 20 项读取、跨域及写入／私有路径拦截通过，Pages 提交 `247c1eca4f7fae0d06a9ceb1bee3d661a14d1c78` 已构建。四宽实际浏览器与28次静态响应字节核对通过；当前为闭市数据、0 规则／0 提醒，不称盘中新鲜报价或实际候选的公网验收。见[本轮记录](acceptance-public-monitor-projection-20261207.md)。前期[恢复记录](acceptance-monitor-recovery-20261203.md)、[原发布记录](acceptance-public-monitor-publication-20261124.md)及[五分钟记录](acceptance-five-minute-runtime-publication-20261124.md)保留原范围。

| 入口 | 内容 | 写操作 |
| --- | --- | --- |
| `https://yangmingsjtu.github.io/laicai/` | 行情、买卖候选提示、规则摘要 | 无 |
| Funnel → 本机 `127.0.0.1:8064` → 固定本机只读结果 | 仅 `/api/v1/monitor`、`/health` | 全部拒绝 |
| `http://127.0.0.1:8062/` | 新专用监控应用、规则编辑及高级入口 | 仅本机 |

Funnel 不连接本机完整 API 的端口。公开应用没有账户、研究、模拟、审计、命令回执、文档或管理接口，也不启动第二个采集器。CORS 仅允许 `https://yangmingsjtu.github.io`，不使用跨站 Cookie 或通配符。

## 当前边界

此部署不升级、重启或切换旧日常／研究数据库。监控专用数据库为 `0051_intraday_monitor`；本机主源为腾讯，已有有限盘中新鲜行情证据，efinance 保留显式可选。桥不持数据库凭据、不直连 SQL、不请求行情来源，只读取原受控本机 API 的保存结果；新合法上游实例须仍匹配原批准 root、deployment、source 与目标身份。来源匿名再展示用途仍未核实，见[独立用途复核](tencent-public-display-review-20261207.md)。未配置、过期、闭市和读取失败明确显示状态，不以 DEMO 或零价格替代。公开部署验收与盘中新鲜行情、实际提醒、旧日常库切换、多日运行分别记录。

## 当前后台入口

2026-12-08 已完成同机、同专用库的受控静态资产修订，本机 `http://127.0.0.1:8062/` 使用新界面。原 profile、bootstrap、凭据、数据库和来源节奏保留；新的不可变 deployment 选择新静态目录与明确批准的 backend source，不覆盖原 profile 中的旧绑定。

| 当前绑定 | 值 |
| --- | --- |
| 原监控根目录 | `C:/Users/40144/AppData/Local/LaicaiMonitor/96b19e2b12a8405d8343b17081e07a40` |
| 新 deployment | `a25e670e60a8404aa3574518b5673fc7` |
| deployment SHA-256 | `cec77d06f3f07c8f387a7dca5be018499fd340d6a56703b4cfe1982b4797b02d` |
| 批准 backend source | `1091c07f1a183aafd4efc443d519a2a4df575d562b40ee1334cbd87b31bcc3b6` |
| 本机静态目录 | `D:/GitHub/laicai/.local/monitor-stage-a-20261208-6f2c1a71e0ca4d0c8e6bb66f5229571c/normal-candidate-2` |
| 采集守护任务 | `LaicaiMonitorWatchdog_96b19e2b12a8405d8343b17081e07a40_a25e670e60a8404aa3574518b5673fc7` |
| 新只读桥根目录 | `C:/Users/40144/AppData/Local/LaicaiMonitorPublicBridges/3e55771809fa4ccaa26ccdd3c19cbbc4` |
| 桥任务 | `LaicaiMonitorPublicBridge_3e55771809fa4ccaa26ccdd3c19cbbc4` |

PostgreSQL 15434、本机应用 8062、原空态公开 API 8060、腾讯中继 8063、只读桥 8064 仍绑定回环；Funnel 保持指向 `http://127.0.0.1:8064`，本轮未改其映射。来源仍由唯一采集器每 300 秒请求，后台只读观察为 60 秒。原规则、事件、命令和行情历史保留，来源 journal 原前缀延续，重启仍有 300 秒冷却。

只读查看当前两个任务（PowerShell 7，从仓库根目录执行）：

```powershell
pwsh -File scripts/monitor-watchdog-task.ps1 -Operation status `
  -Root C:/Users/40144/AppData/Local/LaicaiMonitor/96b19e2b12a8405d8343b17081e07a40 `
  -Deployment a25e670e60a8404aa3574518b5673fc7
pwsh -File scripts/monitor-public-bridge-task.ps1 -Operation status `
  -Root C:/Users/40144/AppData/Local/LaicaiMonitorPublicBridges/3e55771809fa4ccaa26ccdd3c19cbbc4
```

本轮首次 `47da050db8194c48886476c4bb8dbc59/d82681de663d4036b007b2ef5454c826` 执行在原七个进程已正常停止后，于旧任务移除阶段未完成，原结果保持未确认。后续在新目录独立核对原停止票据并续接，没有重跑原停止或改标首次结果。续接[本机结果](../.local/monitor-static-production-continuation-20261208/09ba9582afe340589d9a2f8f59fa5641/eb7704d913a54f3099e71a1b22bf93c2/result.json)为 `local_cutover_verified_external_https_pending`；[原父进程结果](../.local/monitor-static-production-continuation-20261208/09ba9582afe340589d9a2f8f59fa5641/launches/de03e27e5e56440a88159ffacd9f9c62/parent-result.json)记录 Popen 与两个 Native 实际退出 0、句柄关闭。它证明本机版本切换，不代替该新后台的实际公网 HTTPS、盘中新鲜行情或买卖候选验收。

随后原五分钟冷却后的自然检查成功，02:00新公网四宽及02:02本机四宽实际只读浏览器均通过；两份原proof和实际正文另存，见[第一批完整验收](acceptance-monitor-stage-a-20261208.md)。当前仍是闭市、正式0规则／0提醒，盘中新鲜价格与实际候选不在该通过范围内。

### 2026-12-07 历史入口

以下保留上一次接入时的绑定；旧任务和旧桥已在本轮正常停止并精确退役，不作为当前启动入口。

2026-12-07 当前采集 profile 为 `C:/Users/40144/AppData/Local/LaicaiMonitor/96b19e2b12a8405d8343b17081e07a40`，同库守护修订 `71bebbfbf05c420088fff1bca511b18c`，原任务 `LaicaiMonitorWatchdog_96b19e2b12a8405d8343b17081e07a40_71bebbfbf05c420088fff1bca511b18c` 保持。PostgreSQL 15434、本机应用 8062、原空态公开 API 8060 和腾讯中继 8063 均只绑定回环。新只读桥为 `C:/Users/40144/AppData/Local/LaicaiMonitorPublicBridges/b16b8e4ae2a4417c93fea1286066386d`，独立任务 `LaicaiMonitorPublicBridge_b16b8e4ae2a4417c93fea1286066386d` 自然启动并绑定回环 8064；Funnel 仅将原独占 `/` handler 从 8060 精确转到 8064，保留 8060 供回退。原 source `c27df349…`、profile／bootstrap／deployment／active／supervisor-active 摘要及原 API runtime 全相同。后台状态只读观察为 60 秒、来源仍 300 秒。旧 unknown／锁保留，旧日常／研究数据不变。见[本轮接入](acceptance-public-monitor-projection-20261207.md)、[行情记录](acceptance-tencent-main-monitor-20261207.md)与[同库恢复记录](acceptance-monitor-automatic-recovery-20261207.md)。

原采集后台启动、查看和正常停止见[后台说明](monitor-background-runtime.md)；新桥的独立控制及回退见[桥运行说明](public-monitor-bridge-operations.md)。桥 Task 使用当前用户登录与自然分钟调度，正常停止不复活已在独立 TEST 核验。未实际重启 Windows 或重新登录，不称开机未登录守护、注销运行、休眠恢复或多日稳定。后续旧前台方法仅用于独立测试，不应与已有服务争用 8060 或 8064。

## 一次性工具准备

GitHub 现有仓库 `YangMingSJTU/laicai` 为公开仓库，可使用免费 Pages。此前大量源码尚未跟踪；本批用户明确授权将可构建项目源码提交到 `origin/main`，提交前排除本机配置、凭据、数据库、依赖及临时产物。Pages 仍独立发布静态文件。

Tailscale 使用免费个人账号。官方 Windows 安装包已下载至 `.tools/tailscale/`，数字签名验证通过；本机现已安装并由用户完成首次账号授权，实际域名为 `legion2022.tail01ae2e.ts.net`。产品访客不需要 Tailscale 账号或客户端。登录工具账号与产品登录是两件独立的事。

```powershell
& 'C:/Program Files/Tailscale/tailscale.exe' login
& 'C:/Program Files/Tailscale/tailscale.exe' status
```

Funnel 可用性及网络延迟需要实际外网验证，不将免费服务描述为付费可用性承诺。Funnel 的 `--bg` 保存转发配置；Windows 注销后继续运行另需按官方说明开启无人值守，本机 API 与数据库也必须持续运行。

## 历史独立公开 API 方法

以下是原独立前台测试方法，不是当前生产启动或回退命令。当前 8060 由同机受控后台管理，Funnel 指向 8064；不得直接执行以下命令争用端口或覆盖现有映射。当前版本的正常停止、静态资产回退及桥重绑定见[桥运行说明](public-monitor-bridge-operations.md#静态资产版本的正常回退)。

在**已核实目标和来源权限**、已按独立流程准备好当前 schema 的终端中，设置数据库 URL。不要把数据库密码写进本文件、Pages 变量、浏览器配置或命令参数。

```powershell
$env:LAICAI_PUBLIC_MONITOR_ENABLED = '1'
$env:LAICAI_PUBLIC_MONITOR_ALLOWED_ORIGIN = 'https://yangmingsjtu.github.io'
# LAICAI_DATABASE_URL 由私密本机环境提供；沿用本机监控的读取配置。
& backend/.venv/Scripts/python.exe -m laicai.market.intraday_public_server --port 8060
```

该进程前台运行，按 Ctrl+C 正常退出；这不是自动开机守护配置。使用前先确认 8060 空闲，不采用已有端口占用者。验证 `/health` 及监控实际响应后，核对 Tailscale 已有转发配置，再开启隧道；不得重置不属于本产品的转发。

```powershell
& 'C:/Program Files/Tailscale/tailscale.exe' serve status --json
& 'C:/Program Files/Tailscale/tailscale.exe' funnel --bg --https=443 http://127.0.0.1:8060
```

首次 Funnel 操作可能要求在账号管理页面启用 HTTPS/Funnel。本轮 CLI 自动启用链接在用户浏览器返回 404；不要据此改付费计划或覆盖全部策略。用户实际截图确认的入口为：展开左上导航 → Access controls → JSON editor；右侧 Funnel · Beta 区域底部有 Add Funnel to policy，必要时先向下滚动该侧栏，操作后若 Save 变亮再保存。当前 Policies 内容页只有三种规则标签，不能在其中寻找 Node attributes。另在 DNS → HTTPS Certificates 启用 HTTPS；原 MagicDNS 已开启。账号实际启用后重验 CLI 输出与公网 HTTPS，不能只凭保存策略称为隧道可用。使用实际返回的 `https://<machine>.<tailnet>.ts.net` 地址，不使用示例域名发布。

## 仅发布静态产物

```powershell
# 不带 --publish：只构建并封存本地产物，不写 GitHub。
& backend/.venv/Scripts/python.exe scripts/publish_monitor_pages.py `
  --api-origin https://实际机器.实际网络.ts.net

# 公开 API/HTTPS 核实后发布同一配置的新构建。
& backend/.venv/Scripts/python.exe scripts/publish_monitor_pages.py `
  --api-origin https://实际机器.实际网络.ts.net --publish
```

脚本把三个公开配置绑定到产物：HTTPS API origin、精确 hostname、`/laicai/` 基础路径。每次使用新的 `.local/public-pages/<id>/site` 目录，仅允许 `index.html`、公开配置、`.nojekyll` 和构建资源，拒绝源码映射与其他文件；它使用独立 Git 对象库建立 `gh-pages` 树，不暂存当前工作区，不改 main，不强推，不上传后端、配置或数据库。凭据仅通过 Git 凭据助手在内存读取。

若已有 Pages 配置与本方案不同，脚本保留原配置并拒绝覆盖。写入前保存未知结果状态，推送和 Pages 配置分别更新回执；push 后再次读取 Pages，创建结果未知时只追加独立核对，不将原创建重标成功。`pages_configured_deployment_pending` 只表示配置已经确认，必须另查 GitHub 构建结果和实际 URL 内容，不能当作公网验收通过。

## 验证与停止

分别确认页面和资源返回成功、API 实际 HTTPS 可访问、浏览器跨域 GET 可读、分钟刷新及过期处理正常；所有写方法与私有查询继续拒绝。公开页面不含规则编辑或高级工具。手机宽度和桌面宽度单独检查。

当前后台与桥均使用各自原控制票据合作停止，并确认原生进程退出和端口释放；操作顺序及正常回退见[桥运行说明](public-monitor-bridge-operations.md)。不要直接覆盖封存静态目录或恢复旧任务来回退界面。历史前台测试停止时，先记录并只撤销本产品对应 Funnel 转发，再对原 API 进程 Ctrl+C；不按端口猜测进程或强杀其他服务。停止隧道不会删除 Pages 页面，页面会显示连接不可用。

官方参考：[Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages)、[Funnel](https://tailscale.com/docs/features/tailscale-funnel)、[Funnel CLI](https://tailscale.com/docs/reference/tailscale-cli/funnel)、[Windows 无人值守](https://tailscale.com/docs/how-to/run-unattended)。
