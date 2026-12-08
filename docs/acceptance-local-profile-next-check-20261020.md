# 基金资料下一真实到期核查验收

## 结论与边界

2026-10-20北京时间14:39，仅通过当前本机API的只读GET，确认基金资料核查已越过原定12小时计划并成功完成第二次真实核查：结果为`unchanged`，原资料快照及报告接收时间保持不变，核查完成时间与下一计划正常前进。当前心跳、12项扫描及API异常观测也可读取。

本次未连接数据库，未重启进程、修改时钟/到期时间/队列/源配置，未直接请求外部来源；HTTP读取不发起采集。真实来源核查结论来自正在运行服务已持久化的核查状态，不用扫描`returned`冒充来源成功。

本次补足[空库启动验收](current-local-start-20261019.md)尚未取得的“下一次12小时核查”证据，不证明下一正式行情窗口、所有周期从未中断、未来报告模板可解析或全产品完成。

## 实际时间线

下表均为北京时间（UTC+08:00）。

| 事件 | 实际值 |
| --- | --- |
| 原报告接收 | 10-19 22:33:50.970933 |
| 原第一次成功 | 10-19 22:33:51.124446 |
| 原定下一核查 | 10-20 10:33:51.124446 |
| 第二次核查开始 | 10-20 10:34:34.670920 |
| 第二次核查完成/成功 | 10-20 10:34:40.511736 |
| 本次只读核对 | 10-20 14:39:12–14:39:43 |
| 当前下一核查计划 | 10-20 22:34:40.511736 |

原定时间取自本机[重启前](../artifacts/current-local-before-restart-20261019.json)及[重启后](../artifacts/current-local-after-restart-20261019.json)回执；两份回执的原成功、原下一计划和快照一致。新开始时间晚于原计划43.546474秒；成功后的下一计划恰为12小时后。本次没有将尚未到来的下一计划写成已执行。

## 资料身份保持

- 当前`profile.summary.snapshot_id`、两份原回执的`profile_snapshot_id`和当前公开资料按`FundProfileBatch`校验后重新计算的快照摘要，全部等于`4c577346563fdf6df36dfa4a04a36a508cc1733ed98eae26f404df965f7e6d00`。
- 当前`report.received_at`为`2026-10-19T14:33:50.970933Z`。该字段参与现行快照摘要；重新计算仍匹配原回执，证明当前读取的报告接收时间并未被第二次核查完成时间覆盖，而不只是凭界面文案判断。
- 当前官方文档SHA-256为`c58a800bd564014e2d49826a0e9ccd965fdee8333a37f138e41442ad71dfe0ad`；报告期仍为2026-01-01至2026-06-30。资料是期末事实，不是当前资产规模、现行费率或完整持有成本。
- 本次只读API不能直接统计数据库快照总行数；不将“快照身份相等”扩大为全库行数未变或全业务无写入的证明。

## 受控API回执

核对基址为`http://127.0.0.1:8000`。以下五个GET均返回HTTP 200、`Cache-Control: no-store`，未输出连接URL、进程环境、口令或日志原文。

### 核查状态：完整14字段

`GET /api/v1/instruments/XSHG:510300/profile-refresh`，本次实际JSON如下：

```json
{
  "checked_at": "2026-10-20T06:39:12.717305Z",
  "collection_enabled": true,
  "consecutive_failures": 0,
  "contract": "fund-profile-refresh/v1",
  "expires_at": "2026-10-20T06:40:12.717305Z",
  "instrument_id": "XSHG:510300",
  "last_attempt_at": "2026-10-20T02:34:34.670920Z",
  "last_finished_at": "2026-10-20T02:34:40.511736Z",
  "last_success_at": "2026-10-20T02:34:40.511736Z",
  "next_attempt_at": "2026-10-20T14:34:40.511736Z",
  "outcome": "unchanged",
  "reason_code": "PROFILE_REFRESH_UNCHANGED",
  "snapshot_id": "4c577346563fdf6df36dfa4a04a36a508cc1733ed98eae26f404df965f7e6d00",
  "state": "scheduled"
}
```

此处`expires_at`限制本次状态展示的新鲜度，不是报告失效时间，也不能用这份历史回执证明以后在线。

### 其余读取的必要字段与形状

| 路径 | JSON形状/本次必要值 |
| --- | --- |
| `/api/v1/instruments/XSHG:510300/profile` | 顶层`{as_of,data_mode,instrument_id,items,next_cursor,quality,summary}`；`as_of=2026-06-30`、`data_mode=real`、`quality.status=partial`；报告接收时间与摘要见上文 |
| `/api/v1/research/collection-status` | 顶层`{message,metadata_as_of,reason_code,retry_minutes,scheduler,simulation_enabled,status,window,worker_last_scan,worker_reason,worker_status}`；`status=configured`、`worker_status=online`、`worker_last_scan=2026-10-20T06:38:19.198829Z`、`simulation_enabled=false` |
| `/api/v1/system/scans` | 顶层`{checked_at,configuration_match,coverage,cycle_started_at,expires_at,items,scope,threshold_seconds,worker_mode}`；`scope=real`、`worker_mode=research_only`、`configuration_match=matched`、`cycle_started_at=2026-10-20T06:38:19.180045Z` |
| `/api/v1/system/incident-monitor` | 顶层`{attempt,authority,checked_at,contract,enabled,history_complete,interval_seconds,last_commit,observer_context,process_started_at,scope,stale_after_seconds,state,valid_until}`；`contract=platform-incident-monitor/v2`、`authority=serving_api`、`state=recorded`、`scope=real`、`history_complete=false` |

扫描`coverage`为全部12项：`market_collection`、`registered_observation`、`market_research`、`fund_distributions`、`fund_profiles`、`backtest`、`prediction`、`corporate_action`、`account_valuation`、`account_comparison`、`decision_window`、`order_confirmation`。前7项`fresh/returned`，后5项明确`not_scheduled/REAL_SIMULATION_NOT_SCHEDULED`。其中`fund_profiles.last_scan=2026-10-20T06:38:19.218571Z`，仅表示入口扫描正常，不代替上文`unchanged`成功回执。

观测器`process_started_at=2026-10-19T14:33:48.636472Z`；当前`attempt.cycle=965`、`attempt.outcome=recorded`、`last_commit.confirmed_at=2026-10-20T06:38:58.265776Z`、`source_outcome=sampled`、`delivery_outcome=no_pending`。这些证明此次读取存在近期记录，不证明完整异常历史、所有告警已送达或金融事务获准。

## 仍需独立验收

下一实际正式行情窗口及正式观察、跨日/多日任务故障恢复、更多资料核查周期、下一官方报告模板，以及个股资料、完整TTM和真实金融链路，仍须按[TODO](../TODO.md)继续实现和验收。本记录不开放真实模拟，不更改原库，也不将当前初始化观察改称正式观察。
