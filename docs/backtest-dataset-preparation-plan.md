# 历史回测数据准备方案

状态：固定配方、同页入口与正常Worker报告链已[有限验收](acceptance-dataset-preparation-20261024.md)。真实封存输入、四宽交互、原报告与受限403通过；空输入另用独立PG/ASGI核验。前六轮unknown与最终新库通过分别留档，完整产品计划继续。

## 1. 要解决的主流程断点

原 `BacktestPanel` 只能列出现有数据集，空列表时没有准备入口。现已在原回测工作区完成“预览本地封存数据 → 明确登记 → 选择该数据集 → 原有确认与创建回测”，不增加页面，不自动采集或启动任务。

真正空库没有封存行情、日历和观察发布时，只能显示前置缺失；登记入口不能凭空补齐数据，也不把“尚未登记”一概写成“执行证据未审核”。

没有发布版本时沿原入口先创建并发布，不伪造默认版本，也不发送带假发布 ID 的预览请求。

## 2. 三条路径与选择

| 路径 | 收益与限制 | 决定 |
| --- | --- | --- |
| 同页 CLI 引导与重新读取 | 复用原命令，改动最少；仍要求用户找上下文并操作终端，主流程不闭合 | 仅作故障说明 |
| 固定已审配方预览与明确登记 | 复用可信适配器、原内容地址与原回测写者；范围容易核验 | 本轮推荐 |
| 通用审核配方与任意期间 | 可扩展，但当前缺少其他完整执行审核；不能从价格许可推导规则、行动和用途许可 | 后续独立设计 |

最小版本不增加迁移：沿用 `backtest_datasets` 的不可变输入、证据和内容地址主键。不新增持久预览、审批或命令表；以后若增加持久审批流程，再单独决定迁移。

## 3. 当前唯一合法配方

- 品种固定 `XSHG:510300`、CNY、不复权；价格预热从 2026-01-05 开始，核算区间固定 2026-02-02—2026-06-30。
- 使用 `assume_after_close`，当地收盘后 180 分钟决策；日线下一开盘仅为研究执行代理。
- 保留真实收取时间及未知历史发布时间；公司行动为空来自原事后覆盖审核，不代表提前知悉。
- 配方证据、规则、日历、完整封存快照及逐条行情哈希均沿原转换器核验。缺日不能补零、按工作日猜测或退到较旧好快照。
- 只允许个人本地受限历史研究；`derived_export_allowed=false`，不开放正式预测、模拟、托管或再分发。
- 审批字典成员资格允许该受限研究；对应布尔值 `false` 控制导出，不能误解为全禁用，也不能改成 `true`。
- 一个配方可由不同合法封存快照生成不同内容地址数据集；这不允许扩大日期或给任意新数据贴“2026 上半年”标签。
- 发布版本必须匹配品种、原策略代码及 180 分钟延迟。当前默认30分钟版本不能被静默修改，应提示选择或重新发布匹配版本。

## 4. 推荐 API 与封闭 DTO

### 只读预览

`GET /api/v1/backtests/dataset-preparation?release_id=<canonical UUID>`

仅允许一个明确的发布 ID，拒绝未知或重复查询参数。用户点击后读取该品种最新封存快照及其真实发布锚点；后补发布可没有固定MA结果。读取不扫描全局目录，不触发外采、队列或补数据，不从坏最新记录回退。

响应采用新封闭合同，字段如下：

~~~text
contract: "backtest-dataset-preparation/v1"
release_id, instrument_id, checked_at: UTC
state: "no_input" | "blocked" | "ready" | "registered"
reason_code: 固定枚举或 null
review_id, review_hash: 固定审核身份
view_context_id, dataset_id: string | null
candidate: null | {
  snapshot_id, warmup_start, label, data_mode, currency,
  start_at, end_at, availability_policy,
  decision_delay_minutes, rules, corporate_action_coverage, basis,
  derived_export_allowed: false
}
~~~

`basis` 复用现有数据来源摘要，保留条数、收取区间和未知发布时间数量；不返回 OHLC、完整执行输入或不存在的登记时间。可构建但版本不兼容时可展示候选摘要，状态仍为 `blocked`，按钮禁用。

GET 使用单次 RR／READ ONLY、`autoflush=False`。先非锁定 `check_research(lock=False)`，再 `_build_input(check_capability=False)`；不能直接调用内部会执行 FOR SHARE 的 `build_input()`。核对时点只描述本次读取，不是后续写入许可。

### 明确登记

`POST /api/v1/backtests/datasets/reviewed-registration`

~~~text
{ release_id, view_context_id, review_hash, expected_dataset_id }
~~~

请求不得包含价格、任意证据、规则、标签、起止日期或导出开关。入口仅请求服务器执行已审可信适配器，不提供上传、审批或证据篡改接口。

POST 沿用写来源校验和现有访问控制；重新加载原发布，fresh SHARE 核验研究能力、品种、配方、来源、日历、完整快照及版本兼容性，再重建并比对预期内容 ID。上下文缺失或变化时拒绝，不改用最新数据。

统一返回 200 及封闭 `backtest-dataset-registration/v1`：原 `release_id/view_context_id` 与现有 `Dataset` DTO。仅在事务提交及会话退出确认后返回成功；复用既有行时保留原登记时点。提交或退出不明返回静态未知结果，不声称回滚成功。

登记本身不入队。用户仍须独立核对资金和执行假设，再调用原 `POST /backtests/runs`；原版本／时点／环境／用途门禁继续 fresh 核验。

## 5. 内容地址、重试与权限

- 提取或复用纯内容 ID 计算，保持原 `input + evidence` 规范和 `dataset_id="content-addressed"` 占位语义；预览与登记不得各写一套摘要。
- 原主键与 `ON CONFLICT DO NOTHING` 提供同内容幂等；返回前重验已存在行，不刷新时间或默默覆盖标签、输入与证据。
- 网络断开或响应丢失后，保留原发布、上下文、审核哈希和预期 ID；显式重试同请求，不生成新的目标或自动选择最新候选。
- 只取消未完成 GET。隐藏、切换版本或卸载不取消已提交登记；晚响应不能更新另一版本。未知结果未确认前不自动创建回测。
- 预览后撤权、输入变化或版本不符仍拒绝写入；历史报告继续按原只读权限读取。禁止把缺少显式 disabled 当成来源或执行审批。
- 不修改 `REAL_EXECUTION_APPROVALS`、真实来源许可、冻结核算模块、原金融环境清单或依赖锁；不改写旧数据集、任务和报告。

## 6. 同页交互

原空态内增加“准备历史执行数据”，初始只解释前置条件；用户点击“预览本地封存数据”才发送 GET。

核心区常显品种、固定核算日期、180 分钟决策、条数、来源收取时点和“真实价格受限研究／不可导出”。费用、日历、公司行动的事后依据、完整哈希和公开引用用原生 details 同页展开；完整金额与长哈希自然换行，按钮至少 44px。

明确确认后才能“登记这份数据集”。成功后精确选择响应中的数据集，并更新原列表；不能因列表排序、前 100 项限制或选中项缺失退选另一个数据集。已登记候选支持同内容重新确认，不宣称新建。

输入不足、缺交易日、不支持品种、版本延迟不符及权限撤回应给出各自静态原因。纯空库提示先取得合法封存行情；不提供自动联网兜底。新预览族的失败不清除独立历史报告。

## 7. 验收范围与停止条件

1. 新 owned TEST 空数据集场景：仅正常创建品种和匹配发布、尚无封存行情或数据集时，预览返回 `no_input`；GET 前后全库、序列和队列不变。完全无发布时仍显示先发布，不伪造目标。
2. 纯边界与 PG 写者：完整合法样本、原内容 ID、同请求重复／并发、丢响应重试仅一行，原登记时间不刷新；确认前零写。
3. 拒绝日期扩展、股票或错品种、默认30分钟等不匹配版本、坏最新证据、日历缺口、哈希篡改、重复参数及预览后撤权；不退旧好记录或改审批。
4. 正常 API／页面：预览、登记、精确选择、原创建回测；只有实际正常 Worker 消费并读到固定报告后，才宣称完整任务链通过。
5. 真实正例必须使用已有合法封存原件及原收取时点，不发生新真实来源 IO。若材料不可用，只记录工程或合成 TEST 验证，保留真实正例缺口。
6. 校验旧金融环境摘要与无关事实保持；真实受限数据导出仍拒绝，登记不产生正式预测、订单或模拟账户。
7. 前端覆盖读取取消、身份切换、未知写结果、重试和窄屏完整内容；浏览器夹具成功不能代替正常 API／来源链。

## 8. 预计改动文件

- 新后端 `research/backtests/dataset_preparation.py`、`dataset_preparation_schemas.py`；路由接入原 `backtests/routes.py`，无需新增顶层导航。
- `backtests/service.py` 仅抽取共享内容 ID／兼容性校验；`baostock_dataset.py` 保留固定配方和 CLI，避免 HTTP 调用 CLI 或配置全局日志。
- 新前端 `DatasetPreparation.tsx`、独立严格 API 解析器及局部样式；在 `BacktestPanel.tsx` 原数据集区域接入。
- 对应纯测试、隔离 PG、正常 API 和四宽浏览器验收独立留档；不为演示扩大许可或伪造真实数据。
- 已按有限验收范围同步 README／TODO／技术方案；不据此勾选完整T18/T19/T20。

## 9. 当前源码依据

- `baostock_review.py` 的固定证据与日期常量，[执行审核](baostock-execution-review.md)保留用途及H1边界。
- `baostock_dataset.py::_build_input` 重建原封存输入；原CLI登记入口继续独立。
- `dataset_preparation.py` 的 `read/preview/write/register` 与封闭schemas分别处理只读摘要和明确写入。
- `backtests/service.py` 的 `dataset_content_id/validate_registered_dataset/check_release_input/create_run` 复用内容身份、完整性、兼容性及原任务冻结。
- `backtests/routes.py::_PreparationRoute` 只封装两个新接口，不改变原任务/报告/导出合同。
- `DatasetPreparation.tsx`、`dataset-preparation-api.ts`、`dataset-preparation-command.ts` 处理显式读取、严格DTO与未知写状态；`BacktestPanel.tsx` 精确选中后沿原确认/创建入口执行。
