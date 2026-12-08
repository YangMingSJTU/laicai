# 公开只读看盘部署准备记录

日期：2026-11-23（Asia/Shanghai）。本记录对应 Pages 独立前端、本机公开只读接口及免费 Funnel 接线；不增加产品登录。截止当前记录，账号侧 Funnel/HTTPS 尚未启用，**Pages 尚未发布，不是公网链路验收通过**。

## 实现范围

- `frontend/public-monitor/index.html` 与 `src/public-monitor/` 是独立入口，不加载本机 App、认证、账户、审计或规则命令 store。仅匿名 GET 固定 monitor URL，无 Cookie。
- public build 使用独立输出，不读 `.env` 文件，不自动注入 Vite 环境变量或复制 public 目录；只绑定精确 HTTPS Funnel host、API origin 和 Pages 基础路径。输出公开配置清单，无 source map；构建时拒绝私有业务模块混入。
- 独立 public ASGI app 固定允许 `/health`、`/api/v1/monitor` 与合法 GET 预检，其他路径、写方法和编码绕过拒绝。CORS 精确 Pages origin，默认关闭，独立 engine 生命周期，不启动 collector。
- 未配置数据库及来源时，GET 返回真实空 `unconfigured` 合同，health 同为 unconfigured；已启用实际来源而缺数据库则 503。没有 DEMO 回退或真实行情声明。
- publisher 只将封存后的静态字节放入独立 `gh-pages` 树，原工作区和 index 不参与；不强推，不修改 main，不改变仓库可见性，不覆盖陌生分支或不同 Pages 配置。GitHub 凭据只在内存中使用，HTTP 禁止带凭据重定向。先核真实只读 API/CORS，写入前保存未知结果及原 commit。

## 有限验证

| 验证 | 实际结果 | 边界 |
| --- | --- | --- |
| public/monitor 前端专项 | 25 通过、1 原跨栈 opt-in 跳过 | 默认两 worker；跳过不是实测 |
| 前端 lint、格式、TypeScript 与本机构建 | 通过 | 本机完整构建仍有原大 bundle 提示，无性能结论 |
| 独立 public build | TEST host 与实际 host 均成功 | 实际 host 封存不代表已发布 |
| public 后端联合非 PG | 123 通过，其中 public 70 | 不合并成不重叠全仓数量 |
| public 实际 PostgreSQL | 1 通过，0 跳过 | 新自有 TEST 集群；ASGI TestClient，非 TCP |
| public 无数据库实际 TCP | 20 个请求通过 | 仅本机 8061；不含公网 TLS 或真实报价 |
| 构建页面四宽 | 1440/1024/390/320，4 项通过 | 闭合 TEST DTO；不是实际 HTTPS 上游 |
| publisher | 27 项通过 | 临时本地 bare Git、模拟 HTTP；不代表 GitHub 写入 |

PG 原件保留在 `.local/test-public-monitor-reader-5942e6894b5b4611b71e64ade40ce249`。创建明确 TEST 行情、规则及候选后，public 原 DTO 正文 1476 字节；全 79 表、129 个保护与实际序列组件指纹在读取前后保持。私有请求在 SQL 前拒绝；public engine 独立 dispose；原 pytest、pg_ctl smart 及持有 postgres 原进程退出均为 0，集群停止后保留。该验证不扩展真实数据公开展示权限。

最终无数据库 TCP 原件：`.local/test-public-http/d514470ade1c43a8883d7ada541f8495/result.json`，20 份实际 body/headers/hash，原 server thread 退出与 engine cleanup 均确认；主验证进程退出 0。较早 `.local/test-public-http/a9321ead64114cc0b6429db1078d7575` 对应变更前无数据库 503 行为，保持原记录，不重新标记为最终行为。

浏览器原件：`artifacts/public-monitor-pages-smoke-20261123-b36d2c95-v2/browser`。每宽五个实际收到的 TEST 响应正文带 hash，核对无私有请求、子路径 reload、未配置和坏响应撤价、无横向溢出。四宽截图复核通过；独立 4186 预览已释放。首轮新 smoke 选择器未匹配包含子文字的价格 div，失败原件保留；改精确节点后另起新目录，不提高 deadline/worker 数。

实际 host 的仅构建回执：`.local/public-pages/db340d09af664f32836cb53f9988c9ce/publication.json`，仅五个文件：HTML、CSS、JS、公开配置和 `.nojekyll`。状态 `built_only`。源库 main 和远端 Pages 均未写入。

## 部署现场状态与余项

GitHub 实际账号及仓库管理权限已在内存凭据下核实，仓库公开，Pages API 404；没有改可见性。Tailscale 官方签名有效的 1.104.7 安装成功，服务 Running，用户已连接；实际域名 `legion2022.tail01ae2e.ts.net`。原 Serve 配置为空；MagicDNS 已启用，HTTPS certificate domain 与 Funnel capability 尚未出现，CLI 等待账号授权。用户报告自动启用网页 404，手动入口按新版 Node attributes / DNS 指导，尚未收到成功启用结果。

本机最终公开 reader 监听 `127.0.0.1:8060`，未配置数据库/来源，GET 实际返回空 unconfigured。启动观察在 `.local/public-monitor-deployment-20261123/launch-observation.json`，含 PID、native birth/image 与执行会话；该进程依赖本次执行会话，不声称 Windows 开机守护或多日常驻。两次更新代码前的 PTY Ctrl+C 观察到 CLI `server_stopped`，但外层 PTY 退出均为 1，未采集独立 native exit；原状态分开保留，不称完整控制协议验收。

接下来分别完成 Funnel 属性/HTTPS、实际公网读取和 CORS、Pages 发布与资源字节核对及真实浏览器读取。数据源接通、当前日常数据库准备、开机守护和多日验证另列；没有升级或重启旧日常数据库/服务，不把本轮 TEST 或未配置状态当作分钟行情能力上线。
