# 公网页面读取恢复验收（2026-12-08）

本轮已确认：用户正在查看的旧版公开盯盘脚本不能解析当前行情 v3 正文；原用户浏览器标签页整页重新加载后，根代理实际观察到“来财 · 今日机会”与五个候选的 13:28 报价。这里只证明该标签页的本次恢复，不将缓存列为已确定原因，也不代表所有设备已经修复。

入口为 <https://yangmingsjtu.github.io/laicai/>，公开 API 为 `https://legion2022.tail01ae2e.ts.net`。排查未修改采集源、后台服务、Tailscale、代理或防火墙，未生成正式规则。

## 1. 旧页面与协议不兼容的证据

根代理只读查看用户 IAB 原标签页 3，实际观察到它仍在运行 `assets/index-C-8RUwWV.js`，展示旧公开盯盘页面。该脚本可精确匹配本地保存的旧发布：

| 项目 | 用户原页面对应发布 | 排查时已发布的新页面 |
| --- | --- | --- |
| 提交 | `10eee83197ef92dab68141a903db508776a7f582` | `345b0d1bfea99250792a49ffa68734f21a449859` |
| 主脚本 | `index-C-8RUwWV.js` | `index-DKUf21h2.js` |
| 脚本 SHA-256 | `b8d9c318f6df65363963b6332785f8386481113e8df8e12146386d4b8e1777d6` | `0e39f29aba8476c9f7ab0baf121ad3ba187a9deb6187c1acfc7e6bcdc245fd1a` |

独立审查使用 TypeScript AST 从原旧编译包提取解析入口及其 16 个依赖声明，在无 DOM、无 fetch 的隔离 VM 中离线执行。没有启动旧应用，也没有改写输入正文：

| 原始输入 | 实际离线结果 |
| --- | --- |
| 2026-11-24 保存的真实 `intraday-monitor/v2` HTTP 正文，SHA `30e3967cce472d47a34d6a785733c55ac84b763fe2c7accd099893ced97c4872` | 通过，返回 v2 |
| 本轮 13:16:22.581893 保存的真实 `intraday-monitor/v3` HTTP 正文，SHA `030996e139797878c49912cb866c7663decaff6a64f71155d857f0f9cb06b8f1` | 拒绝，`MonitorApiError / INVALID_RESPONSE` |

旧入口只在 `contract === 'intraday-monitor/v2'` 时进入 v2 解析器，其余输入进入严格 v1 解析器。因此当前 API 返回 200，并不保证这个旧页面能展示内容。没有放宽旧解析器或把未知字段转成示例数据。

原件：

- [旧解析器重放](../.local/public-cache-version-audit-20261208/1a01ec5f96b843fd8fa25a7eae8bac8e/parser-replay.json)，SHA `00cf937eb04cde6b4ff2fef0c8a543a18a7a4c2eaa2c4f8280914e7e9cc256fa`；原工具 `76472c` 实际退出 0。
- [独立版本审查](../.local/public-cache-version-audit-20261208/1a01ec5f96b843fd8fa25a7eae8bac8e/independent-version-audit.json)，SHA `96de5a753a1ad80157598cbda9e1e8033f7ed292a9e523a8470d9fb4d3c57eac`；摘要工具 `6e1a2b` 实际退出 0。

## 2. 版本更新缺口与尚未证实的原因

新旧 `public-monitor-config.json` 原字节完全相同，SHA 均为 `f8b458fb6bbec00cb8f65a7301ad6a6b50a47abe8143cdc359fb0ff71b701383`，内容只有 API origin、预期 host 与 base path，没有 UI build ID 或支持的行情协议版本。

排查时的“更新结果／刷新行情”操作只重新读取 API；定时轮询与隐藏后恢复读取同样不会替换已经加载的 JavaScript。带内容哈希的脚本文件名可以区分构建，但不会主动更新长驻页面。

本轮保存的新 HTML 响应含 `Cache-Control: max-age=600`，所审公开入口代码未发现 service worker。上述事实不能证明用户旧页面具体来自 HTTP 缓存、长驻标签页或历史恢复；未取得对应浏览器缓存命中链，原因保留未确定。

## 3. HTTP、代理与公网边界

北京时间约 13:16，独立只读检查保存了八次成功响应及原正文：

- Pages、monitor、opportunities 各在直连及系统代理路径读取一次，六次均为 HTTP 200。机会接口实收五候选，monitor 实收七标的。
- 本机普通 DNS 将 API 域名解析为尾网地址 `100.83.142.16`，该“直连 API”实际 peer 也是尾网地址；它不能单独证明普通外网访客的通路。
- 系统代理路径实际 peer 为 `127.0.0.1:7890`。既有正常浏览器验收的代理路径证据保持该口径。
- Google 公共 DoH 实际返回 `103.84.155.153` 与 `103.84.155.217`。分别不经代理连接这两个公网 IP，使用原域名作 SNI 并以默认 CA 校验证书，两次均为 TLS 1.3、monitor HTTP 200，实际 peer 与所选公网 IP 一致。
- API 实收 `Access-Control-Allow-Origin: https://yangmingsjtu.github.io`、`Cache-Control: no-store`，未设置 cookie 或允许 credentials。

[连通性原件与正文摘要](../.local/public-connectivity-20261208/bb865838471b4ccf9d197a034af45998/independent-connectivity-audit.json)，SHA `394ac53d1006acd532a721807efe5c3cfb9f85a47699961c51cbfe74f1e7f96c`。原请求工具 `521c31`、`39c0db` 均退出 0，正文独立重开工具 `fcf00d` 退出 0。

这组检查没有复现当时的 DNS/TLS/HTTP 故障；它既不代表另一台外网设备，也不验证用户浏览器的本地网络访问权限。公网 socket 成功与代理浏览器成功为两份独立证据，不合称浏览器已强制走公网 IP。

## 4. 原用户标签页整页重新加载

根代理随后通过 CUA 对原 IAB 标签页 3 执行整页 reload，并通过实际 `getAXState` 确认标题为“来财 · 今日机会”，五个候选及真实 13:28 报价可见。此处记录的是根代理本轮原用户浏览器操作观察；独立审查代理没有再次操作浏览器，也未把离线重放当作这次在线恢复。

整页 reload 与页面内只重读数据的按钮不同。本次观察支持“更新已加载的页面版本后恢复读取”，不证明旧页面留存机制，也不证明所有电脑、移动网络或后续每次加载均已恢复。

## 5. 另一台电脑的独立故障

用户随后确认“这个电脑正常了”，但另一台打开带版本参数的地址后，已显示新版“今日机会”，仍提示推荐结果无法读取。用户直接访问 API `/health` 的结果为“被安全拦截了”。因此不能用旧脚本原因解释该设备的全部故障。

已请求具体拦截页标题、原因及防护产品/组织策略标识；当前尚未收到，不能判定为浏览器站点信誉、终端安全软件或单位网络策略。未关闭防护、绕过警告、更换代理、改 DNS 或创建替代隧道；新版重试不会解除该拦截。

## 6. 本轮代码修复与发布

本轮后续工作包括公开读取的 503 有界重试、闭合错误码展示，以及真正更新页面版本的入口。应区分网络读取失败、服务暂不可用和协议不兼容，避免所有问题都只提示再次重读同一个 API。版本更新应显式进入新 document，不能用自动重载替代用户决定。

本轮只发布前端静态文件，不重启生产后台。保留严格 DTO、原十秒读取期限、180/330 秒有效性与唯一五分钟采集。503 仅延迟250ms重读一次，并与首次请求共用原 AbortController 和十秒预算；隐藏、取消、超时或卸载后不得迟到恢复旧数据。错误分类只展示固定代码，不显示任意异常正文。

首页页脚、推荐读取失败区及公开盯盘失败区增加原生“更新整个页面”链接。仅显式点击才改变当前同站 URL 的 `v` 参数并导航新 document，保留路径、其他参数与锚点；提示保存未提交输入，不清理收藏或 AI 缓存。未增加后台版本检测或自动重载。

| 项目 | 当前验收状态 |
| --- | --- |
| 新 503 重试、错误分类及整页入口专项 | 默认两worker，45项/4文件通过；类型、ESLint及Prettier通过 |
| 整页更新入口真实浏览器回归 | 普通点击触发新document HTTP200、timeOrigin及loader_id改变；5只候选冻结依据和本地收藏保持 |
| 新构建、实际发布提交与 Pages built 确认 | `3bc68f79dab1546695c89aa57ba5142d685cd80e` 已built，5份实际静态正文与测试构建逐字节一致 |
| 新发布后实际请求正文、静态字节与正常 browser close | 1440/1024/768/390四宽48份实际正文通过，正常close；另单页点击链8份实际正文通过，正常close |

冻结记录为 `.local/whole-page-update-20261208/55e04c69142c4ea1a9da14b333fab4f5/freeze.json`，SHA `ca27260e1b071121acd1c13900f8571dae262881cec1cd5d2773f5828a3d70b5`。构建原进程55240及发布原进程64576实际退出0；发布回执保留其原 `pages_configured_deployment_pending`，不事后改写。独立后续核验 `.local/public-pages/3b2d2b4de6d643f88c0c60b9328d0cf5/verification-c45f052d4b674116a52126af13dfe5ce/result.json` 确认当前提交built及全部实际字节；原工具 `b39f2f` 退出0。

四宽原件为 `artifacts/opportunities-recovery-pages-four-width-20261208-3bc68f79/proof.json`，SHA `7f13e7ee29257c3868a317b5abc927ba555e89e0010fe167ca632a61b7f6eae8`，原进程15738退出0。继续使用原严格解析器，未固定要求恰好处于快照阶段；真实行情按原自然期限处理。根代理实际查看390宽首页截图，内容正常无横向溢出。

独立普通单击原件为 `artifacts/opportunities-whole-page-update-live-20261208-3bc68f79-recheck/proof.json`，原工具 `e35495` 退出0。页面timeOrigin从 `1796708419199.6` 改为 `1796708421711`，loader_id改变，实际document请求200；URL仅新增v参数，重新加载本次实际HTML/JS/CSS及机会正文，JS SHA为 `f85bc97773d1ddc9262999a3f3f9d62d0b7694873cbbc7427b1af57c7513f233`。不以同document框架事件冒充整页更新。

保留首个按钮验收 `artifacts/opportunities-whole-page-update-live-20261208-3bc68f79/proof.json` 的原unknown与实际退出1：测试错误引用旧提示文案，点击前断言失败。后续仅在新目录修正该测试断言并重跑，不改写旧结果。上述浏览器实测peer均为 `127.0.0.1:7890`，不得用于宣称另一台被安全拦截的电脑已恢复。

本记录不增加数据授权、实时成交、真实穿越提醒、多日稳定或所有访客网络可达的结论。
