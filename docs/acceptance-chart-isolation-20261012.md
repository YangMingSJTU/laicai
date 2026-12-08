# 图表局部故障隔离验收

日期：2026-10-12（Asia/Shanghai）。范围是行情、历史回测和固定收益对比图的浏览器绘制生命周期，不修改金融计算、来源许可、数据库或既有业务历史。

## 交付行为

- 行情与回测图的初始化、绘制、缩放及监听注册失败时，只显示图表区的错误提示；不填样例曲线，不清空页面其余信息。
- 行情可“重新绘制走势图”，回测可“重试此区块”；只重建画布，不重新请求数据或改写固定报告。行情输入变化、切换另一固定回测报告也可重新尝试。
- 三类图表均在清理前让旧回调失效；监听器和画布独立释放，一方清理抛错不阻止另一方。隐藏零尺寸区域不初始化或缩放，StrictMode 重挂载不遗留隐藏活跃实例。
- 对比图继续使用原有图表专属错误边界；本次补齐监听注册和清理异常，不改变曲线选点、报告摘要或导出字节。

## 自动化结果

先增加故障回归，确认原实现失败，再修复。新增行情 18、回测 19、对比 15 项，共 52 项；其中真实 React 父面板验证报价、判断、原地展开、摘要和下载控件仍可使用。回测测试实际读取两种夹具导出，局部重试不新增 API 请求。

最终前端全量 **48 个文件、1,382 项通过**，18.59 秒：`artifacts/chart-isolation-frontend-verified-20261012.xml`。较早 1,379 项报告不是最终结果，不相加计数。TypeScript、ESLint、Prettier 和生产构建通过；构建仍提示入口 chunk 超过 500 kB，不能据此声称首屏性能已达标。

当时入口 `frontend/dist/assets/index-s5gG6e7N.js`，SHA-256：`32b0f89a4cca24703e7b2a47e9510c82b472a5c1848dbf0f2c7ae23d220acdf9`。后续运行提醒模块产生了新构建，当前入口及全量结果见[新模块记录](acceptance-system-alerts-20261012.md)。未变更后端冻结源码、依赖锁文件或财务导出。

## 浏览器与视觉

实际 Chromium + ECharts 共 **6 项通过、0 跳过**，同一次运行 11.00 秒：`artifacts/chart-isolation-browser-20261012.xml`。行情页覆盖 1440×900、1024×768、390×844；另验证演示市场第二挂载点、回测图、固定对比图。通过 Canvas `getContext` 实际抛错后解除故障，核对核心数据与已展开信息可读、局部恢复不新增 API 请求，回测和对比各实际下载一份 JSON 并检查固定报告内容。

仅连接既有 5173 前端，业务请求全部使用明确的路由测试夹具；非白名单、非 GET 或外部请求拒绝，service worker 禁用。不访问真实 API/数据库，独立配置不含服务启动钩子，不将这 6 项称为真实数据验收。

同日加入顶部运行提醒后，显式拦截其 GET 为独立空夹具，再次 **6 项通过、10.5 秒**；上述 XML 和截图现保存这次最新复验，先前 11.00 秒是当时运行记录，不相加计数。

命令：在 `frontend/` 执行 `npx playwright test --config playwright.chart-isolation.config.ts`；须先已有 5173 服务，本配置不会代为启动。12 张故障/恢复截图均已人工查看，无横向溢出、遮挡或不可读提示。

| 场景         | 故障                                                        | 恢复                                                        |
| ------------ | ----------------------------------------------------------- | ----------------------------------------------------------- |
| 行情桌面     | [1440](assets/chart-isolation-market-1440-fallback.png)     | [1440](assets/chart-isolation-market-1440-restored.png)     |
| 行情平板     | [1024](assets/chart-isolation-market-1024-fallback.png)     | [1024](assets/chart-isolation-market-1024-restored.png)     |
| 行情手机     | [390](assets/chart-isolation-market-390-fallback.png)       | [390](assets/chart-isolation-market-390-restored.png)       |
| 演示第二入口 | [故障](assets/chart-isolation-demo-1440-fallback.png)       | [恢复](assets/chart-isolation-demo-1440-restored.png)       |
| 历史回测     | [故障](assets/chart-isolation-backtest-1440-fallback.png)   | [恢复](assets/chart-isolation-backtest-1440-restored.png)   |
| 固定对比     | [故障](assets/chart-isolation-comparison-1440-fallback.png) | [恢复](assets/chart-isolation-comparison-1440-restored.png) |

## 限制与后续

本次不是全部站内异常验收：动态模块下载/注册失败、浏览器崩溃和大规模历史性能仍未覆盖。现有 T16E 小样本只读历史读取约 41–70 ms，不能推断增长性能；未为减少一次回放引入缓存或弱化完整验证。

2026-10-12 续验：8037 当前组合链只读服务已成功启动，实际三视口浏览器 3 项通过、18.6 秒，真实 PostgreSQL 后检 1 项通过；原全库指纹及四份财务导出保持。日常原库已完成新的停写备份、独立恢复核对、正常升级至 `0028` 及原数据保护核验；新 API 8000 ready 返回 200，运行提醒 GET 也为 200。

持续后台仍未恢复：旧 Worker 已停止，新持续研究 Worker 启动再次被执行策略拒绝，当前 Worker 数为 0、心跳为 late。日常数据库/API 已切换，不能继续描述为旧服务未动；也不能把图表或组合链有限验收当作持续 Worker 通过。真实模拟、新来源及公网部署均未开放，详见[日常服务升级记录](local-daily-service-upgrade-20261011.md)。

10-13 加入独立扫描状态后，原图表故障套件再验 **6 项通过，10.7 秒**，报告 `artifacts/system-scans-chart-regression-20261013.xml`。新扫描请求明确夹具返回 503，仍严格拒绝未映射或非 GET 请求，不访问真实 API/数据库。同步修正旧 PriceChart 单测等待外框即假定 renderer 就绪的异步竞态，实际初始化及重试绘图均断言；原图表业务源码未变，未增加超时。扫描模块验收与日常未装载边界见[记录](acceptance-system-scans-20261013.md)。
