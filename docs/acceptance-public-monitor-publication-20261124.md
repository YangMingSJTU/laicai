# 无登录公开看盘页发布记录

日期：2026-11-24，Asia/Shanghai。入口：[来财](https://yangmingsjtu.github.io/laicai/)。本轮完成真实公开部署及有限读取验证；真实分钟来源、当前日常数据库准备、开机守护和多日运行仍未完成。

## 实际发布

- 现有公开仓库 `YangMingSJTU/laicai`，只新增独立 `gh-pages` 静态发布树，commit `15057c854094335ef7c6dee57f7df04596112169`。main 仍为 `cfcf94ce6581a79f50f1b6c4fc272f66c67ebe2e`，原工作区和 index 没有参与发布。
- 发布清单只有 `index.html`、一个 JS、一个 CSS、公开配置与 `.nojekyll`。实际 API origin 为 `https://legion2022.tail01ae2e.ts.net`，基础路径 `/laicai/`，无 source map 或私有业务入口。
- GitHub Pages source=`gh-pages:/`、build_type=`legacy`、无自定义域名，HTTPS enforced=true；两次独立实际 GET 已确认 Pages built、最新 build 的 commit 精确匹配上述发布。
- 用户已完成 Tailscale 官方账号授权、Funnel 属性和 HTTPS 开启。原 Serve 配置为空，首次 `funnel --bg --https=443 http://127.0.0.1:8060` 最终实际退出 0，持久转发配置只将 443 映射到本机独立只读 reader。

首个发布 CLI 在静态文件推送后返回 `GITHUB_REQUEST_FAILED`、外层退出 1，原 Pages 创建响应未确认。保留原 `.local/public-pages/6638a85f9e7b4afb8659913296cd205c/publication.json` 的 `assets_pushed_pages_unconfirmed`，**不将该原命令重标成功**。后续独立实际 API 原文确认已达到期望状态，位于 `.local/public-monitor-release-20261124/1191109c8f4c41139776b9933bb0e783/pages-reconciliation.json`，并保留对应 pages/build 正文、响应头与 hash。创建失败的具体原因尚未确认；不能将 push 后自动建立 Pages 的可能竞态当作本次已知原因。

publisher 已补 push 后重新 GET、创建响应未知后的单次精确 GET 核对。独立确认保留原创建 unknown，配置不同、缺失或读取失败仍拒绝；不 PATCH、不二次 push。原 27 项加新增 8 项，共 35 项本地 Git／模拟 HTTP 回归通过，Ruff 检查与格式通过；修复后没有为了测试再次写 GitHub。

## 公网 TLS 与只读边界

Google 公共 DoH 返回公网 A `103.84.155.153`、`103.84.155.217`；本机 MagicDNS 实际解析到尾网地址 `100.83.142.16`，二者不能混称。

固定 `.217` 的 curl 使用 `--noproxy '*' --resolve`，保留正确域名 SNI 与正常 TLS 证书校验，四个真实 HTTPS 请求通过：

| 路径／方法 | HTTP | 结果 |
| --- | --- | --- |
| GET `/health` | 200 | public-monitor-health/v1，unconfigured，read_only=true |
| GET `/api/v1/monitor` | 200 | intraday-monitor/v1，真实空 unconfigured |
| POST `/api/v1/monitor` | 405 | PUBLIC_MONITOR_READ_ONLY |
| GET `/api/v1/accounts` | 404 | PUBLIC_MONITOR_NOT_FOUND |

实际响应无 Set-Cookie、无 credentials 许可；GET 的 ACAO 精确匹配 `https://yangmingsjtu.github.io`，响应 no-store。四份原正文／头与 hash 在 `.local/public-monitor-release-20261124/4f893f7486a34154a25d03c99110bee7/http-proof.json`。健康原文 80 字节，SHA256 `223d0d09a9fafd450c8844069a56b2ff4196273c36636a7be0c20e4d338e21e1`。

较早固定 `.153` 直连在 8 秒连接限内超时，curl 28／HTTP000，原件保留在同父目录的另一独立运行文件夹，不重新标通过。后续独立代理 CONNECT 到两个固定公网 IP 均收到正常 TLS 的同健康正文，仅为额外观察，不补改该原直连失败。

## 真实构建页面

`artifacts/public-pages-browser-normal-20261124-9d6f5e23/proof.json` 为通过的真实 HTTPS 页面证据：

- 桌面 1440、手机 390 各完成首次打开、真实 reload 和点击刷新；每宽 3 次 monitor，合计 6 次 200。
- 共 20 份实际响应正文、头和 hash；HTML、JS、CSS、公开配置逐字节匹配原发布清单。`.nojekyll` 是 Git 发布标记，不冒称浏览器业务资源。
- 无登录、账户、审计、规则编辑和高级工具入口，无 Cookie／Authorization／CSRF 或私有 API 请求；页面显示“分钟行情尚未配置”，没有样例报价。无横向溢出，两个真实 document 身份和 timeOrigin 分别保存。
- 两宽最终截图已复核；browser.close 完成、connected=false，原 Node 退出 0。

浏览器实际网络 peer 为本机代理 `127.0.0.1:7890`，proof 明确 `normal_browser_transport_observed`、forced_public_ip=null。此证据证明当前正常浏览器传输路径下的 Pages→API 实际读取；不声称浏览器绕过代理直连公网。独立固定公网 TCP 证据与之分开。

首轮浏览器强制公网 pin 实验发现实际仍经代理，严格检查拒绝，保留 `artifacts/public-pages-browser-20261124-734bca21/proof.json` 为 unknown；该轮 browser 正常关闭。后续另开目录验证正常用户路径，不改原实验标准、不改系统代理、防火墙或网络策略。

## 保留边界

当前公开 API 未配置数据库和真实分钟行情源，仅公开明确的 unconfigured 空状态；尚无实际行情、非空规则／提示、通知送达、采集或交易结论。原本机完整 App 的编辑与高级工具留在本机，本轮没有升级或切换旧日常数据库，也没有增加产品登录。

本机 reader 仍由当前执行会话持有。Funnel 的 `--bg` 仅保存隧道配置，不代表 API、PostgreSQL、Windows 注销后或开机自启已完成；机器／后端停止时公网页面的读取会不可用。公开部署成功与常驻运维分别维护，不声称 SLA 或多日稳定。
