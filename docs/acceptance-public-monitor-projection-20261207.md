# 公网看盘结果接入（2026-12-07）

本轮目标是让所有访客在同一个免登录页面读取本机的真实报价和提醒。来源仍由本机每 300 秒采集；公开页面每 60 秒读取已保存的结果，不增加行情采集器，也不提供规则写入或交易接口。正式环境当前没有提醒规则，不用 TEST 提醒填充公开页面。

## 部署方式

保留现有专用数据库、腾讯中继、8062 本机应用、8060 空态公开应用及其原守护任务。新增只绑定 `127.0.0.1:8064` 的只读结果桥，限定读取原 8062 的监控结果，并核验原运行身份。Tailscale Funnel 仅在新桥验证通过后把本产品的原 443 转发从 8060 调整到 8064；域名和 Pages 地址保持。

桥不读取数据库凭据、不直连数据库、不调用 SDK 或行情来源，不转发访客指定的 URL、路径或身份。公开路由仍仅为 `/health` 和 `/api/v1/monitor`，跨域只允许现有 Pages origin。时间戳和提醒期限沿用本机原值，读请求不更新新鲜度。

## 原状态与证据

切换前读取时间为 `2026-12-07T12:34:52Z`（北京时间 20:34:52），原件位于 `.local/public-projection-activation-20261207/a85d68639f18409d86d68a1259a0f6fa`。原本机 API：

- 数据库迁移头 `0051_intraday_monitor`，来源指纹 `c27df34978257be994d10c5ec18f08ae11f8b44ce3a3059f978fe4a7ff4d7757`。
- API 实例 `f08a41e4-9528-4879-a69b-958e22b00bf1`；监控结果为 2 个证券、0 条规则、0 条提醒。
- 五分钟采集、每分钟只读状态检查仍保持；当时为非交易时段，整体 `availability=scheduled`，不称为盘中新鲜数据。
- 原 Funnel 443 唯一 `/` handler 指向 `http://127.0.0.1:8060`，完整原配置会在切换前再次封存。

## 验收状态

已完成的独立检查：

- 桥 36 项专项通过，包含闭合 TCP、真实 Node 校验、固定上游路径、不跟重定向、完整正文、并发上限及静态错误。任务工具 75 项纯检查通过。
- Node 合同与新浏览器验证器的 52 项纯检查、publisher 52 项 pytest、17 项相关前端测试及 lint/build 通过。旧未配置浏览器验证器保留；纯检查不计为实际公网验收。
- 新正式桥根 `C:/Users/40144/AppData/Local/LaicaiMonitorPublicBridges/b16b8e4ae2a4417c93fea1286066386d` 已准备，配置摘要 `31b90e8b148f0fe53d745b10de56065cf4659f75069397a5e3abef71b95e71da`，桥脚本摘要 `47f024e901790d4039a667c9f3a90d933a8373dc8c33906698159592f8bfd045`。
- 北京时间 20:50 的正式桥直接只读预检通过，原运行票据、原生进程、监听和运行时在读取前后匹配，完整生产 parser 通过，约 1.219 秒；2 个闭市证券、0 规则、0 提醒。预检时未启动桥 Task、未切 Funnel。原件为 `.local/public-projection-activation-20261207/a85d68639f18409d86d68a1259a0f6fa/private-reader.json` 及 `private-reader.body`，不将闭市空价计为盘中新鲜报价。

## 自然恢复与正式启动

独立 TEST 原件为 `.local/public-bridge-watchdog-test-20261207/038a0eb1adb945df93693cb4015da8b5/`。自然首次启动后仅对 TEST 桥注入退出86；原 host／launcher 均实际86、端口释放；下一自然分钟启动同配置的新实例。旧代的 `original_outcome=unknown` 保留，不伪造正常完成。随后原合作 STOP、两个原生退出0、排空、句柄关闭及端口释放均通过；再经过一次自然调度，Task 终态0且没有新 run、active 或监听。明确没有持有该短命 no-op 的原生退出。Task 精确移除及独立父工具实际0，20原件和33条命令记录经离线二审。只读了两次 TEST health，没有上游监控、SQL或来源请求，不是整机重启或多日证据。

正式任务 `LaicaiMonitorPublicBridge_b16b8e4ae2a4417c93fea1286066386d` 安装原进程／原生均0、句柄关闭；安装不自动 resume 或调用 Task.Run。另次显式 resume 原进程／原生0，原命令 `2d0d3896dbc34983991df075c2d50e5c`，随后自然启动 run `9bd81fd58e7d41cea28617ebae8dca51`。原 ready、原监听及本机实际 health／monitor 正常。

上述正式原件在 `.local/public-projection-activation-20261207/a85d68639f18409d86d68a1259a0f6fa/`：`task-install.process.json`、`bridge-resume.process.json`、`production-start.json`。原采集 source、profile、bootstrap、deployment、active、supervisor-active 摘要和原 API runtime 全相同，见 `producer-preserved.json`；这不是一次新的 SQL／PG OID 身份检验。

## 实际公网与 Pages

切换脚本在原桥 host／launcher 原生句柄和精确8064监听核验期间，保存并两次核对 Funnel 原完整配置，才执行定向变更；最终 deep compare 只有原443的 `/` handler Proxy 从8060变为8064，其他键不变。原8060空态应用及原采集后台保留。原命令实际退出0。

独立直连公开IP `103.84.155.217:443`、默认验证 `legion2022.tail01ae2e.ts.net` 证书、不用应用代理的20项HTTPS检查通过，原工具实际0。正文逐一重开，长度和SHA匹配；GET health／monitor200，六类写方法（含未知PURGE）405，私有／编码／尾斜杠404，查询422，错误Origin403，GET预检204、写预检405。响应 no-store／nosniff、精确跨域、没有 Cookie／允许凭据。闭市原监控与本机原行情／接收时钟对应，仅每次 checked_at 和原后台自然采集状态更新；读请求不续期。原件为 `after-https/597a868422f84def89c454247b0d8a4f/`，离线二审通过。

此前 `103.84.155.153` 的第一次检查只收到11个正确HTTP响应，第12次连接在TLS握手超时，原工具退出1；`after-https/925de0f96ee44ce3af76711aaed80376/` 的 unconfirmed 和独立终态保留。第二次使用当前DNS的另一个公开IP、原15秒超时不变。后一次通过不证明所有公网节点或持续可用性，也不改写前次失败。

publisher 只上传独立看盘构建的5个白名单静态文件，未暂存或推送本工作树、main、后端或本机配置。实际工具退出0，回执 `.local/public-pages/2e227cac36f94f9faf404ed939374f06/publication.json`；提交 `247c1eca4f7fae0d06a9ceb1bee3d661a14d1c78`，随后GitHub Pages latest build实际 `built` 且commit相同。GitHub构建不代替下列独立页面字节检查。

四宽1440／1024／390／320实际 Pages 检查通过，每宽正常打开、真实文档重载和显式刷新各一次。原 Node／外层工具实际0，浏览器正常关闭并断开；40个已收正文均重开、大小与SHA对应，28次静态响应逐字节匹配新发布原件、12次实际监控 GET 均通过完整生产 parser。所有40请求均GET，没有账号、私有API、规则写入或来源请求，三类错误列表均空。四张刷新后原截图经实际查看，320正常换行、没有横向截断，0规则与0候选文案正常。

浏览器原件为 `artifacts/public-monitor-live-browser-20261207-ef83fa02/`，含 `proof.json`、`independent-reopen.json`、`tool-terminal-57320.json` 和 `visual-review.json`。主proof SHA256为 `c73015405edd63b197253b77c88df8e4d9e53f5c9a81f8f4640415b6f66d2331`。浏览器实际 API peer 为正常配置代理 `127.0.0.1:7890`；它与前述无代理直连公开IP的HTTPS检查分开记录，不能拼成浏览器强制公开IP链，也不能把原 `.153` 失败重标为成功。有限打开／重载／手动刷新不等于自然60秒轮询或持续可用性证明。

机器重启、多日稳定、盘中新鲜价格及实际候选的完整公网链不在上述闭市检查的已通过范围内。

## 来源用途

用户已明确要求所有访客看到同一份行情和提醒，这取代此前产品选择的公网关闭状态。腾讯免费接口匿名公开转发用途仍未取得明确许可，不能把用户发布指令、开源 SDK 许可、五分钟采样或隧道可用性写成数据授权。具体一手材料与适用范围见[独立来源核验](tencent-public-display-review-20261207.md)。
