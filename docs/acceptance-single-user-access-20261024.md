# 单用户访问门禁有限验收

默认关闭的单用户登录单元已通过工程回归及自有无数据库 TCP 到构建页面验收。支持密码登录、受保护接口、退出与重启撤销；没有部署公网、配置 TLS、切换日常0033、修改金融许可或新增迁移。完整 T20 不勾选。设计与配置见[实现方案](single-user-access-plan.md)。

## 实现范围

服务端采用固定成本 scrypt verifier 和最多八个内存随机会话，原始会话 token 不入 store。Host、实际 scheme、Origin、CSRF、请求头和登录 JSON 均有严格边界；实际 KDF 并发为一，登录预算五次／六十秒。HTTP 只允许回环 origin，HTTPS 分支仅有 ASGI 校验，没有代理或 TLS 部署。

当前构建 capability 是启动约定，不能冒充 JS 已加载证明。服务端有界读取并冻结 HTML，再注入无秘密的登录标记；前端未准入不挂 App。每次准入独立 QueryClient／epoch，旧响应和迟到 body 不回填新会话；默认关闭时直接返回原 fetch Promise。退出收起当前 document，不取消或重放已提交写入。

服务端三十分钟闲置按认证业务请求计算，轮询也可保活，但绝对八小时不续。前端按原 DTO 的保守期限锁页。没有跨标签即时清屏、MFA、密码找回或持久登录审计；原本机写入 guard、审计三生产者、备份合同和金融算法保持独立。

## 最终工程回归

| 原始运行 | 终态 | 原件 |
| --- | --- | --- |
| 后端完整非 integration，session28094 | 20978通过、5条件跳过、1457未选中；exit0，544.21秒 | `artifacts/auth-backend-full-final-20261024.xml` |
| 前端完整，session34736 | 7459通过、26条件跳过；exit0，240.96秒 | `artifacts/single-user-access-frontend-lifecycle-final-20261024.xml` |
| 启动／闭合reporter／有限helper专项，session33348 | 319通过；exit0，15.04秒 | `artifacts/auth-access-safety-final-20261024.xml` |

187项后端专项含于完整20978，75项前端定向含58新项与17既有审计测试，不重复相加。后端保留两个既有第三方警告，五项跳过为Unix权限三项及Moutai显式进程两项；前端跳过为跨栈opt-in，并非真实来源通过。Ruff、ESLint、Prettier、生产build与`git diff --check`通过，DOM仍为原两workers。

三个原件 SHA256 依表顺序为：

```text
be233299882ade69fa042117e02f026071066973620ab787044c32f82f2d7631
90c60d5ef6759f9cd2eea1708b8c4848370d1a815b03af2db80c7a2e26453a66
bcbd80ab4032cda168d15a43679fb1d60c673c138ea1b281b1192c6a1e6ad86a
```

## 实际 TCP 与四宽页面

最终新目录为 `artifacts/single-user-access-f7d90f7e88344be8b2eab7f6d2db7418/`。原始session60411退出0，UTC `2026-10-23T21:00:57.010459+00:00` 至 `21:01:27.093004+00:00`。helper使用正常`create_app`与有限Uvicorn生命周期，但不是正式launcher或runtime握手验收；固定8047最初无任何TCP占用，数据库明确未配置。

两代原API PID42144／48172均exit0。前代在21:01:21.849809确认lifespan停止，后代21:01:23.405293就绪，后代21:01:26.865412正常停止。父HTTP保留六次实际body字节长度／SHA：初次登录200；重启后旧Cookie读health为401；新登录200、health200、退出200，再用该Cookie为401。原Cookie／CSRF／认证body不保留，独核只能对照程序和原runner回执，不能事后重放秘密凭据。

四个原浏览器project均passed、errors0，原node PID4244退出0，终态reporter用时16.037秒。每个project有16个请求与16个最终observations：13个200均`finished/captured`且没有requestFailed；其余为三个确切运维503。扫描与monitor正文未采且finished=false，alerts虽finished=true也未采正文；它们只记实际响应头，不造字节／哈希或声称请求成功终结。未知路径、其它失败状态、任何成功API或资源body失败仍拒绝。每body与request-prefix均有固定五秒采证上限，原测试30秒／总60秒未抬高。

每个project的三次独立health读取实测401→200→401且实际body已取；共16条body哈希包含13个页面成功响应及三次health。全部29个构建资源指纹与最终dist一致；每project实际加载九个资源的字节／SHA和927字节注入HTML独立复算一致。1440／1024／390／320为实际clientWidth，文字和控件geometry无溢出，控件至少44px，八张PNG哈希及尺寸匹配；320不是305工程伴随视口，也不是已验证的classic-scrollbar模式。

当前dist/index SHA为`f89b5650d1a2514c89b6bf369b2d638d695150a79b9fe7f0ffad5b2cbd3b3c60`，入口`index-CzTM5IXG.js`。helper当前SHA为`16098b03ef9944090da77473580b892fb71f4375b42d0aae756c7ed316e5d2ff`；回执没有封存backend源码目录，当前hash不冒称原加载字节证明。

## 秘密与进程收尾

关闭trace、video、自动截图仍不足以阻止Playwright错误上下文泄密。本验收另用`PLAYWRIGHT_NO_COPY_PROMPT=1`、静态失败包装和闭合reporter。真实合成口令／Cookie三种刻意失败保留原runner exit1，三份错误上下文仅静态失败信息，原件留在`artifacts/auth-access-secret-failure-witness-20261024/`；当前319专项另覆盖reporter拒绝覆盖已有结果时runner非零。

最终父程序对65个原文件／10个已知私值扫描零命中；各project另对13个原文件／自己的密码、Cookie和CSRF三值扫描零命中。协议写盘前另检查，不保存原秘密。独核重算65条路径哈希、字节长度、内容SHA一致，但无法重做已经销毁的私值匹配，也不宣称不存在未知秘密。

有限CIM采样绑定原Popen持有句柄和birth：18个承认样本、一个跨退出拒收样本，采到22身份（5node、16chromium、1other），终态全部absent。它不覆盖所有短命进程，也不独立证明每个context.close。两个API的lifespan退出与浏览器身份检查分开记录；最终独立读取8047全部TCP状态为零，未Kill、采用或停止其他进程。

核心原件SHA256：

```text
receipt.json          e7628bdfa80d39d9764fd049604df5c521a31755415644a776b0c52f710ce69a
browser/results.json  e5af7c242bd3e8ae75779608b2d220bd2a95c92ec5805c7095f884702625c57f
browser-processes.json 972dcb712dc2edd5327de2a9b48fdc672d7a708fed32e69e585bc84ffd7ec59b
private-artifact-scan.json ce4298c8bde75031345822871f0c75d9886b1837628025845e6cca62a96d8b83
```

## 保留的候选与后续

前端两次完整候选均7458通过／1失败／26跳过，原件保留。默认关闭Promise直返是必要修正，但未证明它导致原审计过期红测；实际生命周期缺口是ready DOM先于被动过期监听注册，已将两处纯deadline监听移至layout effect，原读取effect、期限和断言不变。后端surrogate、Windows参数ID／换行准备失败及20964通过的旧完整候选也分别保留。

第一TCP `ea313b358367493db6decd99fdafbd1b` 原session90804 exit1：UI到退出，但无界body采证挂到原期限。第二`725c46e4658645a7a084f4b0e951463d` 原session46722 exit1：四宽均记录运维响应body未取，不当作成功；其原采证规则错误要求无DB非成功正文也终结。修正为明确header-only例外，成功正文要求未放宽。第三`a9cbe7d663c9481490f62ccaca4d7942`原session96356 exit0留作前置成功，随后第四另用新进程补最终完整observations守卫。两次失败API均正常退出，第一候选缺早期后代采样证据；当前只读未发现其原窗口遗留node／chromium，不追认完整历史树。

合成测试曾因缺OS环境变量产生字面路径输入法缓存，已补正常OS变量并将新缓存移入`artifacts/auth-access-reporter-ime-cache-20261024/`可恢复保留，未改正常输入法数据。无库、Worker、真实来源、金额UI、TLS、公网部署或日常0033切换证据。下一步回到T15来源／用途证据与30项AC缺口；认证启动协议、TLS、认证配置独立恢复、系统计划及凭据轮换仍单列，不因本单元通过而启用。
