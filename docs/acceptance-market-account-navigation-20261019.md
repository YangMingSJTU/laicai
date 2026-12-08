# 市场所选实验 → 原账户账本验收

日期：2026-10-19。结果：本工程单元通过。范围：PRD 5.1 当前单品种页面闭环的账户导航，不代表完整 AC-01、T19 或产品已经完成。

## 方案与交付

比较另建只读账户页与复用现有模拟盘：前者重复资金、订单、账本和权限逻辑，也增加导航层级；采用后者，代价是必须隔离精确目标、普通账户选择和历史报告上下文。

- 市场摘要核验成功后显示“查看账户账本”；报告暂缺或待更新不阻止已核验账户的账本入口，摘要读取失败则不留下旧按钮。不自动选择最近、最佳或列表首个账户。
- `account_from=market`、`account_release`、`account_instrument` 与原账户、范围组成精确定位；重复、不完整、跨模式或混入策略参数的链接在本地拒绝。URL 是定位引用，不是读取许可。
- 使用既有账户 GET，再核对实际账户、品种、原发布及模式；列表首批 50 项之外、归档或目录不可用时仍可读取明确目标，不回退其他账户。新鲜核验进行中不展示旧现金或操作。
- 市场原固定报告、区间和品种引用保留，账户页仍使用自己的当前账本与报告，不把历史市场报告注入当前财务状态。“返回市场”、刷新和浏览器历史恢复原上下文。
- 手机首屏优先展示账户名称、现金与可用现金；其他账户选择下移，保留页内锚点。订单、持仓、账本及完整依据继续同页展开，不新建二级页面。

## 正确性保护

账户读取的403/404、主体错配及坏响应撤回本目标缓存及同品种市场摘要，不把失败当零余额；普通暂时不可用不推断为撤权。已取消旧读取不能撤回新目标，早先已接受的操作晚到不能复活撤回后的金额或操作。

操作响应除自身完整解析外，还与提交时账户的冻结身份、币种、初始资金、发布版本、规则和哈希核对。合法等时 UTC 写法及规则键顺序可以不同；微秒时点变化、可选规则增删不能通过。操作可能已在后端提交时提示重新读取，不能由前端推断回滚。归档保留原目标和显式归档资格，主动切换账户才清除精确焦点。

滚动位置只在浏览器历史状态保存引用与有限位置，不保存金融结果。每次应用内push生成独立entry ID、replace保留，延迟保存同时核对ID/URL；异步 DOM 尚未长到原位置时最多等待五秒，用户输入立即终止。快速连续滚动和相同 URL 的不同历史条目分别验收。

## 实际验证

| 检查 | 最终结果 | 证据 |
| --- | --- | --- |
| 全前端 | 3,043 passed / 81 files，50.06s | [JUnit](../artifacts/market-account-navigation-frontend-final-v2-20261019.xml) |
| 专用浏览器 | 21 passed，38.9s | [JUnit](../artifacts/market-account-navigation-e2e-final-v2-20261019.xml) |
| 八组既有浏览器回归 | 76 passed，50.3s | [JUnit](../artifacts/market-account-navigation-browser-regressions-final-v2-20261019.xml) |
| 后端非 integration | 7,188 passed；1,212 integration deselected，44.07s | [JUnit](../artifacts/market-account-navigation-backend-20261019.xml) |
| 静态及构建 | ESLint、Prettier、TypeScript 与 production build 通过 | 本机当前源检查 |

专用单元测试包含在全前端中，不重复相加。后端保留两个既有 FastAPI/Starlette 弃用警告；本轮没有真实PG集成验收。production主包仍853.20kB/gzip242.19kB，超过500kB提示未关闭，不能据此宣称增长性能验收通过。

构建对应 `index-DDPQuGtE.js` SHA256 `8989b906f903c6e9479730625405fd01fa33fdddcba483367da8dc9dd55fccd0`；`index-BDrgn23L.css` SHA256 `d3b8eda79357325858acaaf412c15084ffc6612aaea511db3022ecb2b5082ee2`。不新增依赖或改变锁文件。

浏览器覆盖三视口首屏完整现金、第51个账户、归档、目录503、账户坏200/403/404、错误链接零目标请求、撤回及返回、独立当前报告、刷新、Back/Forward和用户明确切换另一币种账户。逐笔账本两条现有事实及两个订单状态已实际断言，路由全部闭合，无真实API透传或账户POST。

验收中发现并修复：

1. 已接受操作晚于拒绝读取返回时可复活旧状态，以及取消后旧查询继续撤回新上下文；加入读取代次与await后取消复核，保留回归。
2. 形状合法的操作响应可更换冻结元数据；新增冻结字段核验及微秒/可选规则对抗检查，合法等时/键序差异继续通过。
3. 浏览器Forward在异步账户DOM尚短时恢复到0；改为本条目有限等待。旧按URL缓存又会串位：`M@1000→A@500→新M@2000→Back A→Back旧M`实际得到2000。[旧码红证据](../artifacts/market-account-navigation-equal-url-red-20261019/)保留；改entry ID后同一用例严格恢复1000，Forward第二M严格2000。
4. 旧账户浏览器用例的全局GET白名单落后于现有提醒组件，首轮7项拒绝`/system/scans`，见[原失败报告](../artifacts/market-account-navigation-browser-regressions-20261019.xml)。只补精确全局路径，扫描/提醒显式503、监测用受控夹具；账户行为/下载断言不删、无任意路径放行，最终76项通过。

## 三视口截图

全部为明确TEST合成账户；15张均实际查看。首屏现金与可用现金完整可见，摘要/逐笔分开命名；返回图保留原固定报告和位置。订单状态另有浏览器断言，不把下列账本图冒充订单卡截图。

| 宽度 | 市场来源 | 账户首屏 | 资金摘要 | 展开逐笔 | 返回市场 |
| --- | --- | --- | --- | --- | --- |
| 1440 | [来源](assets/market-account-1440-source.png) | [首屏](assets/market-account-1440-target.png) | [摘要](assets/market-account-1440-summary.png) | [逐笔](assets/market-account-1440-ledger.png) | [返回](assets/market-account-1440-returned.png) |
| 1024 | [来源](assets/market-account-1024-source.png) | [首屏](assets/market-account-1024-target.png) | [摘要](assets/market-account-1024-summary.png) | [逐笔](assets/market-account-1024-ledger.png) | [返回](assets/market-account-1024-returned.png) |
| 390 | [来源](assets/market-account-390-source.png) | [首屏](assets/market-account-390-target.png) | [摘要](assets/market-account-390-summary.png) | [逐笔](assets/market-account-390-ledger.png) | [返回](assets/market-account-390-returned.png) |

## 运行与未完成边界

本单元不新增后端接口、依赖、迁移或金融计算，不改冻结金融源码和环境绑定。既有账户读取仍可能取得行锁，不能称为市场投影的 RR/READ ONLY 事务。

浏览器使用闭合 TEST 合成路由，不连接真实 API 或数据库、不允许账户写入；这不证明真实模拟授权、源数据覆盖、持续 Worker 或五分钟处理能力。原0028保留源、日常库与应用服务不因本单元切换；8037独立副本与适配入口仍待确认。正式预测/模拟许可、日常金融整链、完整来源转换、安全持久审计及整个 T19 继续待验。
