# 策略运行总览实现方案

## 目标与边界

在“我的策略”草稿编辑器上方增加已发布版本总览。每行对应一个精确 release，不替用户选择最新或最佳版本。同一草稿的多个版本可以独立运行。核心区展示名称、假设、品种、算法、版本、输出类型、配置意图、核验状态、可见账户数和最近任务更新时间；哈希、检查与观察时间在原页展开。

筛选默认收进“筛选与排序”同页展开区，结果先于复杂控件占据首屏。核心区假设最多两行，完整原文、精确品种身份及所有依据仍能在本行展开；不以缩小数字换取密度。窄屏标题区只保留必要内容和带可访问名称的刷新按钮，TEST 标识不能隐藏。

本模块只读，不增加调度服务、迁移、开户、启停或真实模拟许可。刷新总览不覆盖未保存草稿；归档不等于停止，配置启用不等于后台在线。

## 方案选择

| 方案                             | 可行性           | 实现效率                 | 兼容性                     | 架构适配                               | 变更风险                         |
| -------------------------------- | ---------------- | ------------------------ | -------------------------- | -------------------------------------- | -------------------------------- |
| 前端逐条读取版本、运行和账户接口 | 可复用接口       | 初期快，请求随版本数增加 | 无模型变更                 | 读取时点分散，账户接口会锁定并重放账本 | 不适合列表状态与完整筛选         |
| 后端只读聚合与批量预读           | 复用现有运行核验 | 初期稍多，避免逐条查询   | 无迁移，原调用保持默认行为 | 单次 RR 只读事务、统一时点与状态口径   | 需验证预读完整性、预算与过期撤回 |

采用第二种。自用初版返回完整的有界结果，不先引入跨请求分页快照。候选上限 200，超限明确要求收窄筛选，不能截断后冒充完整。前端可分批展开这一次响应中的行。

## 接口约定

`GET /api/v1/strategies/overview`，`Cache-Control: no-store`。

查询参数：`scope=real|fixture`（默认 real），`q`（去首尾空格，最多 80 字符），`category_id`，`asset_type=etf|stock`，`algorithm_id=dual-ma|price-momentum`，`desired_state=disabled|running|paused|stopped`，`actual_state=disabled|running|paused|stopped|blocked`，`include_archived=false`，`sort=published|name`。空筛选表示全部。fixture 仅允许独立 TEST 数据库，不随演示模式自动切换。

响应为 `contract: strategy-overview/v1`、`scope`、统一 UTC `checked_at`、`expires_at`、规范化 `filters`、`categories: [{id,label}]`、`capacity: 200`、`total`、`items`。完整派生并应用状态筛选后，`total === items.length`。

每项为 `release`（现有完整 Release DTO）、`instrument: {id,name,symbol,venue,asset_type,currency,timezone}`、`category_ids`、`runtime`（现有 ObservationRuntime DTO）、`visible_account_count`。release.instance 与 runtime.instance 一致；runtime.checked_at 与响应一致。发布时间倒序、release ID 升序作稳定决胜；名称排序使用 name.strip().casefold() 升序、发布时间倒序、ID 升序。搜索去首尾空格、保留大小写，以 SQL ILIKE 文字包含匹配冻结名称、假设和品种名称、ID，转义通配符。

## 读取与状态约束

候选经 scope、归档和静态筛选后，以 CAP+1 检查容量。完整有界候选批量预读实例、版本锚点、品种、五类调度元数据、心跳、真正最新观察、精确任务指针、快照、日历与来源证据。预读模式缺项不能回退逐条查询。证据读取也设独立预算，超限关闭而非取样。

复用原 runtime 派生顺序和来源许可核验，不重新定义“运行中”。坏的新观察不能退回旧好记录。市场分类使用显式成员，不按交易所猜测。账户仅按精确 release、scope、未归档、role=strategy 分组计数，不读账本或隐藏基准。

有效期最多 60 秒，不能跨越支撑当前状态的心跳、专属检查或观察新鲜度边界。过期、刷新失败时撤回当前正向状态；保留的静态目录必须明确带旧时点。403、畸形响应或身份不一致清除该读取族。不得把任务 updated_at 称为执行开始或完成。

## 实现与验收

- [x] 后端只读聚合、批量读取及容量与身份边界测试。
- [x] 前端总览、完整筛选、同页展开和草稿隔离测试。
- [x] 正常 writer 准备的独立空库 HTTP 验收；全表、序列与保护前后对照，无日常资源切换。
- [x] 实际构建页面的宽窄布局与故障撤回验收。此项为实际公共DTO的封闭浏览器重放，不是监听API网络联验。
- [x] 独立审查、相关回归、README 与 TODO 同步。具体范围见[验收](acceptance-strategy-overview-20261021.md)。
