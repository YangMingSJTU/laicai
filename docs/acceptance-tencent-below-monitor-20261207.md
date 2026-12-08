# 腾讯真实下穿盯盘有限验收（2026-12-07）

本次独立 TEST 验收完成：4 次真实腾讯报价自然采样，先保留 6 条非目标上穿事件，随后发现 14 条 `ETF:SH.510300` 下穿候选（买入候选 7 条、卖出候选 7 条）；fresh、candidate、expired 三阶段均完成实际构建的四宽只读浏览器验证，并在原正常 STOP 后收齐进程、句柄和工具真实退出证据。

这是一次盘中有限验收。96 条规则是首样本后预先冻结的工程 TEST 条件，不是生产规则、自选推荐或交易建议；本记录不表示多日稳定、OS 重启、Task 自动重试、非空历史恢复或未过期候选的异常撤回已通过。

## 范围与固定输入

- 独立新 TEST 根：`C:\Users\40144\AppData\Local\LaicaiMonitorTests\2965330fb4ce4bfb9e0083042bb83add`。
- 数据库：`laicai_test_monitor_2965330fb4ce`，schema `0051_intraday_monitor`；六字段身份保存在该根的 `bootstrap.json`。未采用旧 passed 库。
- 原 v2 run：`15440a1112134b5f857b3eeb9ea8c455`；case 目录为该根下 `live-source-acceptance/e7d215efdd8b4fdaa7e15a3b32feca48/`。
- 本机端口：local `8267`、public app `8268`、PG `8266`、relay `18063`。端口空闲结论仅属于各原观察时刻，不能用于判断后续恢复任务的当前状态。
- relay 配置：`C:\Users\40144\AppData\Local\LaicaiMonitorSources\01c26492c4fc47f39945f1c7976fd8ee\relay-config.json`；provider `tencent`，source ID `tencent-local-monitor-v1`。
- 固定标的：`ETF:SH.510300`（沪深300ETF华泰柏瑞）与 `STOCK:SH.600519`（贵州茅台）。原 GB18030 响应中的名称、价格字符串、前收盘与源时间分别保留并核对。
- normal 构建：`.local/monitor-state-ui-build-20261203-e6b23660/normal`。未重建或替换该冻结资产，未使用 route/fixture 注入。
- 主浏览器证据：[`artifacts/tencent-below-live-20261207-5e7068ae/`](../artifacts/tencent-below-live-20261207-5e7068ae/)。私密 parent 与辅助原件：`.local/tencent-below-wait-20261207/5e7068aeef0b4c03b211a4b742e96575/`，下文简称 `P/`。

初始化 helper 实际退出 0，原 bootstrap PG smart stop 与 PG exit 0 均已确认，随后没有启动该 TEST 的 host/PG/source。受界本地 parent 等到上海 `2026-12-07 13:01:00`（UTC `05:01:00`）；等待上限为单调时钟 3600 秒。`05:01:01.399069Z` 的启动准入原件记录四端口全空、原 profile seal 不变，随后 `05:01:01.434420Z` 启动冻结 wrapper。等待不是 Codex 定时自动化，也不是采集成功证据。

固定入口为 `scripts/run_tencent_below_acceptance.py`，其调用原 driver：

```text
verify_tencent_monitor_live.py --run --root <新 TEST 根>
  --target-direction cross_below --samples 4
```

保留原首样本 60 秒限制、采集 300 秒间隔、候选 180 秒有效期与 expired 浏览器回执 45 秒窗口。没有改报价、源时钟、阈值网格或旧验收原件。

## 自然采样与真实事件

四个实际 HTTP source attempt 的开始时间间隔为：`302.417343`、`300.394816`、`300.452402` 秒。这里比较原 source `started_at`，不把页面每 60 秒读取数据库解释成新行情，也不声明精确每 300 秒的 SLA。

| 原样本 | 已验证行为 | 本轮累计真实事件 | 累计目标下穿 |
| --- | --- | ---: | ---: |
| 1 | 首个真实样本；据此预先冻结 96 条 side/direction 工程条件 | 0 | 0 |
| 2 | 96 条规则只建立首个 baseline，未补穿越 | 0 | 0 |
| 3 | 产生 6 条非目标 `cross_above`；继续等第四样本 | 6 | 0 |
| 4 | 产生 14 条目标 `cross_below`；旧 6 条历史保留 | 20 | 14 |

96 条冻结网格已从第一个真实样本独立重算，全集与 `frozen-rule-requests.json` 相同；冻结时间早于第二次实际上游 attempt。96 条创建均通过正常 API 确认，规则、命令和实际事实保留在原 case 中。

14 条下穿均属于 `ETF:SH.510300`，其中 `buy` 7 条、`sell` 7 条；不能据此声称贵州茅台也覆盖了下穿。目标事件的原 `quote_at` 为 `2026-12-07T05:16:11+00:00`，本次采样价格为原字符串 `4.054`。原 `valid_until` 均为 `2026-12-07T05:19:11+00:00`，没有续期。

独立离线重开了四个原 Tencent body、捕获 observation、各轮 SQL ledger 与原正常 HTTP body；源价格、名称、前收盘、源时间、原接收时间逐样本绑定。Decimal oracle 从相邻真实样本、预先冻结规则和原事件快照重新核算，得到同一 14 条目标。该过程不发新源请求，也不把离线重算当成新的 live 采样。

## 三阶段实际浏览器

| 阶段 | 四个宽度 | 实际响应正文 | 与冻结构建逐字节相等的静态正文 | 实际 monitor GET |
| --- | --- | ---: | ---: | ---: |
| fresh | 1440 / 1024 / 390 / 320 | 64 | 44 | 8 |
| candidate | 1440 / 1024 / 390 / 320 | 64 | 44 | 8 |
| expired | 1440 / 1024 / 390 / 320 | 64 | 44 | 8 |
| 合计 | 12 次宽度验证 | 192 | 132 | 24 |

各阶段原 Node 都实际退出 0；每宽打开与显式刷新各读取一次 monitor，三类错误数组为空、无横向溢出、浏览器关闭完成且随后 disconnected。192 个实际响应正文已重开并核对其原大小与 SHA，132 个 HTML/JS/CSS 等静态正文与冻结构建逐字节比较。API 原 headers 保留，monitor 为 JSON、`no-store`、`nosniff`。

这次是本机 normal App：浏览器还发出了原 shell 的只读 system alerts、incident-monitor、scans GET。不能将其描述成“只有 monitor API”；公开独立入口的读取边界另行验证。浏览器阶段没有执行规则写入、登录、通知授权或新的行情采集；96 条规则由原 driver 的正常 API 流程创建。

candidate 原快照中 14 条目标 `active=true`。expired manifest 在 `05:19:12.202187Z` 后交接；expired 实际快照中这 14 条均 `active=false`，与 candidate 比较除 `active` 外的完整事件字段不变。原行情时间、价格、发现时间和 `05:19:11Z` 截止均保留。

原回执于 `05:19:22.219014Z` 生成，位于原 45 秒窗口内；driver 确认该真实 Node exit 0、proof hash、run、manifest 与回执后才进入原正常 STOP。未把等待本身、预期响应或计划 SHA 当成回执。

已视觉查看 fresh 1440/320、candidate 1440 和 expired 320 原截图。页面继续明确“截至上次采集的价格快照”，源时间、采集时间和读取状态分开，提示位于报价之后、规则表单之前。长页面来自本次 96 条工程 TEST 规则。expired UI 保留历史声明与原期限；本次没有验证逐行过期徽章变化。

阶段原件：

- [fresh proof](../artifacts/tencent-below-live-20261207-5e7068ae/fresh/browser/browser-proof.json)
- [candidate proof](../artifacts/tencent-below-live-20261207-5e7068ae/candidate/browser/browser-proof.json)
- [expired proof](../artifacts/tencent-below-live-20261207-5e7068ae/expired/browser/browser-proof.json)
- [wrapper 原终态](../artifacts/tencent-below-live-20261207-5e7068ae/orchestration-result.json)

## 原进程、退出和数据库边界

原工具 session `39372` 由启动它的 owner 收集，真实外层 exit 为 0；没有把 pipe EOF、JSON 的 selected return code 或其他 agent 的 `Unknown process id` 当成退出证据。原 wrapper Popen/native exit 0，driver Popen/native exit 0，stdout/stderr 原字节大小与 SHA 均重开核对。

Windows venv 有独立 launcher 与实际 Python interpreter。本次原绑定链是：

```text
waiting Python 31816 → wrapper venv launcher 9496
                    → wrapper base interpreter 5344 → driver venv launcher 2448
```

各箭头按实际父 PID、镜像和 native 100ns 出生值分别绑定。wrapper 与 driver 的 Popen/native 原件来自各自启动流程；辅助 wrapper interpreter 观察器直到 `05:06:09Z` 才捕获并持有原 9496/5344/2448，辅助 waiting Python 观察器直到 `05:09:01Z` 才持有原 31816。**辅助句柄是运行中晚捕，不能声称从 launch 时即由这些辅助观察器持有。** 捕获时原进程仍活着，身份与之前保存的原 launch/parent 文档匹配，未在退出后猜 PID。

辅助原工具 session `66579` 与 `38641` 也分别真实退出 0。9496/5344/2448 原 held exits 均为 0且三句柄关闭；31816 原 held exit 0 且句柄关闭。原三工具终态为 `P/tool-terminal-39372.json`、`P/tool-terminal-66579.json`、`P/tool-terminal-38641.json`。

另有两个完全独立、无 source/service/DB 的惯性 Python `exit(2)` / `exit(4)` 小进程，观察到 PowerShell 外层映射成 1，保存在 `P/inert-shell-exit-observations.json`。那只是诊断边界；本次实际外层、waiting Python、wrapper、driver 都为 0，没有把 1 重标成 4。后续证据准入使用明确 v3 父链边界，不能用旧 direct-parent 假设替代真实 venv 结构。

原 cooperative STOP、launch/ready/STOP/result/completed hash 链重开通过，原 runtime result 记录 `apps_drained=true`；原 host、host launcher、PG、relay launcher、relay server 五个 native exits 均为 0，原句柄关闭完成。正常停止不是 Kill。`05:21:41Z` 独立原件重开时 native 查询四端口均空；此结论不延伸至随后可能启动的独立恢复链。

正常采集前后同一 79 表、15 sequence 的原快照比较结果：

| 允许变化的表 | 本次最终 count |
| --- | ---: |
| `intraday_quotes` | 8 |
| `intraday_rules` | 96 |
| `intraday_commands` | 96 |
| `intraday_events` | 20 |
| `intraday_runtime` | 1 |

其他 74 表与全部 15 sequence 保持原件相同。该比较来自原验收快照与离线重开，不在后续正在运行的同库恢复任务中重新查询或写入。

## 公开边界和后续恢复

原 TEST local public app 的实际 GET `http-0001.body` 为 v2 `unconfigured`，`source_id=null`、instruments/rules/alerts 全空，last success/next expected/snapshot expiry/freshness 四时钟为 null；原 JSON、headers、正文大小和 SHA 已重开。此处只证明本机 TEST public app 的空态，没有进行新的公网 HTTPS 浏览器验收，没有授权或验证真实行情公网发布/再分发。

fresh 期间另一个独立 prepare 进程原 Popen/native 都实际退出 0，生成 `live-base` TEST deployment `3acc74fd011643149c5104b8fdcb7f0e`，seal 为 `1e628ed1c5f77e273f219173a8f4abc022169b6aae84a42a2bed40d08ab16bd7`。原 admission 绑定同 run、六字段数据库与 runtime before/after。该准备结果本身不是非空恢复通过证据。

随后同库非空恢复已由独立任务完成，四代保留原 8 报价／96 规则／96 命令／20 提醒，原非空基线清除，见[独立恢复记录](acceptance-monitor-automatic-recovery-20261207.md#真实非空历史恢复)。本次真实下穿记录本身不代替该恢复链，也不证明 Task、OS 重启、多日稳定或未过期候选撤回。

## 原件索引

以下私密路径相对 `P/`；case 原件相对前述原 case 目录。原证据未被修改或重标。

| 原件 | SHA-256 |
| --- | --- |
| case 中的 `result.json` | `eaaa9f2623a024261c5efc2e2ddbf84e40eae7e701666f1175051a71c6b3220a` |
| wrapper `orchestration-result.json` | `7100fb28f9ac375625fd304717a5c2b67b995e5f33f801e66dc1abbd7d07b39f` |
| `below-wrapper/actual-exit.json` | `73149ef825c164f76f5361773c4aa38b16f0a4dd63144e2501baed9b24839b35` |
| wrapper 的 `driver/actual-exit.json` | `c50ca7e742bfc390e504bbdf615e89adcac98beb9dbd810463a2288cccd0fed7` |
| `wrapper-execution-result.json` | `d721793caf120dd9ffd7f30c3606d6f74f8781fef33a6c3b1f9cfc9d5af4a574` |
| `wait-python-native-result.json` | `bc95a834fe7e9f2c82b5a9ab2858d0f2491fdd14006b89353dfcaadb2cc33712` |
| `independent-final-reopen.json` | `38a5d444d44f1bbb472107093a62677285f606453d31c9976ea2f09f709b99db` |
| `independent-final-supplement.json` | `2b1fa545e14b309b31e28f82c61b637e8be38486c9947156fdd2efd927f92fe3` |

case 还保留四轮 `sample-*`、`source-samples-*`、`ledger-*`、两轮 `oracle-pairs-*` / `event-history-*`、前后 database snapshots、96 冻结请求及正常 API 确认、全部原 HTTP bodies/headers、三份 browser manifests、expired request/complete 与 original completed。`P/` 保留两辅助捕获时原件、各原 launch/native/stdio/exit、准备结果和工具真实终态。
