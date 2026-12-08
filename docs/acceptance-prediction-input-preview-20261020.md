# 当前封存输入核对：有限工程验收

## 交付与边界

策略预测区新增手动“核对当前封存输入”：摘要显示已核验与受阻数量，七项检查、原行情收取、观察生成/登记、日历截至、目标日期及完整引用同页展开。无目标仍可读取已有事实；不新增页面、行情采集、预测、账户或交易权限。

[合同](prediction-input-preview.md)对应独立只读GET：显式指定注册观察ID，单个可重复读/只读事务；只按发布选择当前头，不过滤初始化、样本不足、旧实例或未来记录来寻找旧成功。选择变化409；未来/头部元数据损坏静态503，封存成员或证明损坏则200并逐项阻断。证明原run/attempt/request与全部封存引用，按原生成时点纯重演完整性，不返回新方向或发行令牌。顶层永不返回ready。

## 后端与数据库

- 新75项离线/Mock HTTP通过；相关预测/来源回归566通过、6项PG条件跳过。独立复审后修复未来日历误标已核验、当前实例时间/身份不完整及错误响应漏no-store。
- 全量非integration：**8946通过、1308未选中**，86.93秒，两条既有TestClient弃用警告。见`artifacts/prediction-input-preview-backend-all-20261020.xml`。
- 最终真实PostgreSQL/进程内HTTP：**5通过**，控制台耗时45.94秒（与全量测试并行）。每例新建当前0033自有随机TEST库；正常业务函数准备输入、发布，直接调用`execute_run`并注入明确的TEST准备时钟生成注册观察，不启动Worker或监听服务，不证明队列被Worker消费。
- 真实PG范围：正常30样本/目标解日、无目标、样本不足、跨发布/缺ID/实例修订、正常写者生成的未来新头。旧ID409、新未来ID503，不回退旧成功。GET使用系统UTC；历史/未来时点只用于明确TEST准备。
- 每次GET实际断言RR/READ ONLY，拒DML、行锁和advisory锁；动态枚举全部public表（当前0033为53张）、结构保护及序列状态，前后指纹一致。仅删除各例自己新建且名字/OID/所有者/COMMENT一致的库，未访问保留库或清业务队列。不能把这些读取断言扩大为日常服务全库不写。
- 工件：`artifacts/prediction-input-preview-pg-final-20261020.xml`。此前3绿1红暴露错误头部遗漏，保留在`prediction-input-preview-pg-first-20261020.xml`，未放宽断言。最终公开DTO未经改写，由前端原解析器通过1项跨栈验证，见`prediction-input-crossstack-final-20261020.xml`。

初始化、过期/跨窗、坏成员、原发布证明篡改和真实用途精确撤回等其余边界为离线/Mock覆盖，不统称真实PG全覆盖。当前真实预测用途注册仍为空；TEST的用途检查固定“未核验”，不变成真实批准。

## 页面验证状态

- 最终全量前端**3780通过、6项opt-in跳过**；实际PG公开DTO跨栈1项另跑通过，不混成一次全量。聚焦组件/API/原预测面板126项包含在全量中。工件分别为`prediction-input-preview-frontend-accepted-20261020.xml`和`prediction-input-crossstack-final-20261020.xml`。
- 构建、ESLint、Prettier通过；构建仍有既有单包超过500KB的提示。当前资源`index-CXi8md08.js` / `index-h_PytHDQ.css`。
- 最终组合浏览器**33通过、0跳过**，28.7秒：新核对9项，原预测/目标9项，股票/ETF/账户窄屏15项。工件`artifacts/prediction-input-preview-browser-accepted-20261020.xml`。
- 新夹具固定本地构建资源、只接受封闭GET、禁止Service Workers（服务工作线程）；未知请求及未处理页面异常均为0。采用明确的浏览器合成时钟，不改变系统/API/Worker时钟。实际PG数据解析与离线视觉不是同一次全栈浏览器验收。
- 1440/1024/390和独立305px内容宽覆盖摘要、七项展开、完整引用及实际文本几何；305实际`clientWidth=305`，不是“真实320px经典滚动条”证明。默认不请求核对；无观察不猜ID，409最多重取一次，失败/明确撤权/上下文变化/60秒过期均撤旧。
- 视觉回归曾**31绿2红**：平板和手机核心统计被新卡片挤出首屏。将核对区移到核心统计之后、记录列表之前，加载/错误/空态仍保持单实例可用；未放宽原首屏断言、缩字或隐藏核心指标。原红证据`prediction-input-preview-browser-layout-red-20261020.xml`保留。第一轮9红是三条合法请求漏列测试白名单，不算9个产品缺陷。

逐张查看12张新核对图和3张原核心统计图，精选如下。均为明确TEST合成工程数据，不是当前日常库的真实预测。

- 核心统计优先：[桌面](assets/prediction-input-20261020-core-desktop.png)、[平板](assets/prediction-input-20261020-core-tablet.png)、[手机](assets/prediction-input-20261020-core-mobile.png)。
- 向下滚动后的核对区：[七项展开](assets/prediction-input-20261020-expanded-desktop.png)、[手机摘要](assets/prediction-input-20261020-summary-mobile.png)、[305px工程完整引用](assets/prediction-input-20261020-references-305.png)。完整哈希换行保留，不截成省略号。

## 日常API装载

19:47首先正常重载本项目8000 API装载新路由。入口复核发现调用时漏传原静态目录，备用8000页面返回404；保留日志、补回`LAICAI_STATIC_DIR=frontend/dist`后于19:52:08完成受控重载。未迁移数据库、启停研究Worker或前端；不是静态页面恢复前就算交付成功。两轮旧日志均复制留档。

最终实际API PID40328/启动器18836；原40256/39156和中间6524/33548均已退出。日常目标重验仍为`laicai_local_20261020`、OID648138、0033；API客户端端口7356与该库PG会话11976匹配。

19:52:46确认存活/数据库就绪，新OpenAPI路由存在；不存在发布的控制GET返回本处理器的404 `RELEASE_NOT_FOUND`且no-store。13/v3、research_only及配置匹配保持；研究Worker42224/40576及创建时刻未变。股票原成功09:41:24.829754Z、原收据与21:41:24.829754Z下次计划保持，监测器仍启用；5173、8000静态页和当前构建资源均200，真实模拟仍关闭。见[脱敏装载回执](../artifacts/prediction-input-preview-daily-reload-20261020.json)。

当前日常库用户策略发布数仍为0，本次不能声称已展示真实注册观察的预检结果；只证明新接口装载和既有服务保持。首次日期字符串对比曾被PowerShell自动转换为DateTime误报，改用原始JSON字符串逐字段重验即一致，未修改计划或因此重启。

## 运行与未完成项

本模块的实现范围不改金融冻结源码、依赖、审批或0033迁移。日常Worker未启停；真实发行、交易日到期评价、T18隔离Worker确认/重启及全产品恢复仍分别待验，不勾T22总项。API重载后的有限检查不是Worker重启、自然到期或全库零写入验收；全产品目标继续保持。
