# 异常历史按需加载有限验收

日期：2026-10-21。状态：本有限单元通过，四宽加载／故障路径、六类历史证据及前端全量回归已核。本单元不等于完整T19、整页真实性或性能目标验收。

## 实现边界

按[方案](lazy-incident-history-plan-20261021.md)只拆历史子树，不拆整页：`IncidentHistory.tsx`保留展开、范围、筛选和未知ACK请求ID；`IncidentHistoryContent.tsx`按点击加载历史、证据和时间线。打开顶部提醒面板本身不下载历史模块。顶部当前提醒、扫描及监测查询保持原行为。

范围切换重新创建壳；折叠或切换后迟到模块不会挂载过时范围。下载本身不可取消。未知ACK编号跨折叠、筛选和渲染重试保持，跨范围不共享；分页固定水位、权限撤回和原业务组件不改。两份历史CSS仍常驻，未增加依赖、迁移或后端改动。

局部加载占位不阻断其他内容。模块下载失败仅提供“刷新页面重新载入”，明确提醒先保存编辑，不自动刷新，也不承诺当前浏览器缓存的失败模块能原地重取；内容已加载后的渲染失败才支持局部重试。两者均不作为接口撤权、恢复、知悉或健康证明。[React缓存加载结果](https://react.dev/reference/react/lazy)与[当前浏览器HTTP错误缓存边界](https://raw.githubusercontent.com/mdn/browser-compat-data/main/javascript/operators/import.json)是这一取舍的依据。

## 包体与请求

拆分前8个构建文件原样封存在`artifacts/lazy-incident-history-baseline-20261021/dist/`，当前构建共10个文件。统一使用Node `zlib.gzipSync`默认参数计算，区别于Vite显示估计、实际HTTP压缩传输及耗时。

| 口径 | 拆分前 | 拆分后 |
| --- | ---: | ---: |
| HTML引用的常驻JS，含共享依赖 | 1,154,784字节 | 943,008字节 |
| 上述JS逐文件gzip合计 | 311,190字节 | 268,761字节 |
| 常驻CSS | 137,269字节 | 137,577字节 |

常驻JS少211,776字节（18.34%），同法gzip少42,429字节（13.63%）。新历史块212,668字节／gzip43,398字节；新增共享button块30,847字节已经计入常驻口径，不能仅用入口903,260字节计算收益。主入口仍大于500kB，构建警告如实保留。

实际冷行情仍下载原价格图及ECharts运行库；四宽记录均为HTML、入口、jsx、button、CSS、价格图、渲染库成功200，点击历史后才出现历史JS请求及incidents GET。拆分前未重新采集冷页面网络；上表是封存构建比较，不是完整冷路由前后实测，也不证明首屏3秒、P95或增长性能达标。

完整文件大小、SHA及边界见`artifacts/incident-history-loading-bundle-comparison-20261021.json`，SHA `626e043011b8eef5e3418b29adf7ed90c4ed53ecfc4f923c555dd64d0d067714`。

## 实际验收

- 前端全量：**4435通过／12条件跳过**，110通过文件／12跳过文件，48.17秒。新加载7项及兼容组合140项都包含在全量内，不相加。ESLint、Prettier、类型检查和生产构建通过。
- 新浏览器：Chromium **153.0.8010.12**，1440×900、1024×768、390×844、305×844工程伴随宽度，各两场景共**8通过／0跳过／0重试**，23.038569秒。项目实际UTC22:59:36.811–22:59:57.509；305不冒称真实320经典滚动条视口。
- 冷加载：市场及提醒面板均无历史块／历史GET；点击后延迟真实模块，期间无历史GET；释放后真实200、一次历史GET，并同页展开证据和六条时间线。
- 故障：只对真实历史块返回受控HTTP404；局部提示与保存编辑警告可见，历史GET为0，当前提醒和监测仍显示。解除阻断后仅点击明确刷新按钮才产生第二次文档请求、新文档nonce、模块200和一次历史GET。不是同文档模块恢复证明。
- 所有成功HTML／JS／CSS都由新建4174预览实际提供，不伪造成功脚本；业务API严格使用合成GET夹具，未知请求拒绝、Service Worker关闭、无pageerror。未启动API、数据库或Worker，不继承此前真实HTTP模块的能力结论。
- 新16张截图全部逐张检查，根另复核桌面加载、390故障和305恢复图；换行和横向边界通过。截图是滚动定位后的视口，不冒称整段长记录同时可见。根独立核八份证明、16个原PNG哈希、当前块SHA和文档身份，见`artifacts/incident-history-loading-independent-proof-20261021.json`。

原有六家族built离线浏览器共**62通过**，各自闭合合成响应、无监听或真实API。它们与新加载8项分别执行，不合并为一个报告；不声称逐张重新查看全部旧家族截图。

| 家族 | 通过 | 秒数 | 本轮证据 |
| --- | ---: | ---: | --- |
| 研究任务 | 8 | 10.916091 | `artifacts/incident-history-loading-task-regression-20261021/junit.xml` |
| 确认 | 10 | 13.281510 | `artifacts/incident-history-loading-confirmation-regression-20261021/junit.xml` |
| 估值 | 11 | 14.621507 | `artifacts/incident-history-loading-valuation-regression-20261021/junit.xml` |
| 公司行动 | 11 | 16.654472 | `artifacts/incident-history-loading-corporate-regression-20261021/junit.xml` |
| 比较 | 11 | 13.503652 | `artifacts/incident-history-loading-comparison-regression-20261021/junit.xml` |
| 决策窗口 | 11 | 14.6 | 根实际CLI退出0；`artifacts/incident-history-loading-decision-regression-20261021/` |

另实际执行默认未授权开关路径，新加载spec **8项静态跳过**、未启动预览；跳过不是通过。

代表截图：[桌面加载](../artifacts/incident-history-loading-browser-final2-20261021/incident-history-loading-c-eda6e-s-the-real-production-chunk-desktop/loading.png)、[手机模块失败](../artifacts/incident-history-loading-browser-final2-20261021/incident-history-loading-r-250fb-ers-after-the-asset-returns-mobile/module-error.png)、[305同页恢复](../artifacts/incident-history-loading-browser-final2-20261021/incident-history-loading-r-250fb-ers-after-the-asset-returns-engineering-305/page-reloaded.png)。

## 失败留档与资源

首次8场景均因测试把`framenavigated`中的同文档地址更新算作整页刷新而拒绝，原目录`artifacts/incident-history-loading-browser-20261021/`及同名XML原样保留，**不改标为通过**。仅修测试为主文档GET请求和每文档随机nonce双证据，生产代码及dist未为该红测调整；另建final2目录重新通过。原frame事件仍留作诊断。

最终报告：`artifacts/incident-history-loading-frontend-final-20261021.xml`，SHA `72180f4fdd3a41fe2fe11bf9c59aaba9cb36d8e20f2825c074f952c86ecf716d`；浏览器`artifacts/incident-history-loading-browser-final2-20261021.xml`，SHA `3efbf47fe767cd12801da721fcd0e43bb8d85b2cc41beecb923da75b0ad37945`。新块SHA `d36f9f86cea98833b72141f05f149fc39070affc5a7f1baa7ac789d45fcc8ce3`。

根UTC23:02:13独立确认两次自有预览及最终runner进程均不存在，4174无监听；日常API／Worker／前端／PG六个进程启动身份及三监听保持。未操作日常库，未做其全量数据指纹或宣称后台运维记录不变化；见`artifacts/incident-history-loading-resource-check-20261021.json`。与上次封存535源文件比较，仅改历史壳和CSS，新增重内容及加载单测；后端源码无变化，**本轮未重跑后端14725项**。

## 复验入口

先安装仓库锁定依赖和Playwright浏览器；使用已构建的`frontend/dist`，不要收养4174占用者。为每次运行选择新的`artifacts/`子目录，避免Playwright清空旧输出。

```powershell
npm --prefix frontend test
npm --prefix frontend run build
$env:LAICAI_INCIDENT_HISTORY_LOADING_E2E='1'
$env:LAICAI_INCIDENT_HISTORY_LOADING_OUTPUT='D:\GitHub\laicai\artifacts\incident-history-loading-NEW-RUN'
node frontend/node_modules/@playwright/test/cli.js test --config frontend/playwright.incident-history-loading.config.ts
Remove-Item Env:LAICAI_INCIDENT_HISTORY_LOADING_E2E
Remove-Item Env:LAICAI_INCIDENT_HISTORY_LOADING_OUTPUT
```

这组命令不启动业务API或Worker，不需要数据库许可；不要把合成业务响应升级描述为真实服务验收。
