# 当前0047测试辅助门禁维护：离线验收

## 结果与范围

当前测试辅助代码统一使用 `0047_calendar_receipts`、70张表、108项保护和13个sequence，不保留旧结构兼容分支。删除仅用于旧0046纯测试的 `historical_current_context.py` 及其专用测试，移除相应autouse结构注入和假的备份结果校验；现在直接测试正常产品校验函数。

只维护测试辅助代码及说明，生产源码指纹仍为 `7a0e47d2b95b4a0d46b210deb4d015b593571bb311034af47806b95f52d58c1b`。金融条款、金额、冻结业务实现、时钟、截止、重试规则和前端构建均未修改。日常API/Worker未在本维护中重启。

## 验证

- 最终完整非集成后端：**25,635 passed、5 skipped、1,519 deselected**，369.63秒。原运行 `9a6051 / session9416 → 57f21f`，exit `0`；[原JUnit](../artifacts/current47-worker-backend-full2-20261026.xml)及[首封清单](../artifacts/current47-worker-backend-full2-start-20261026.json)保留。1,151个源码/测试/配置文件首尾一致。
- 五个核心辅助模块及直接纯测试：453项通过，包含拒绝旧结构、少表和不完整保护；属于上述全量的子集，不叠加计数。
- 97个相关文件通过Ruff及格式检查，`git diff --check`通过。5项跳过分别为3个Unix权限检查和2个显式Moutai进程opt-in，不称其已通过。
- [50文件与2删除独审](../artifacts/current47-worker-metadata-independent-review-aa76960c09f742b99c6230ffd39f628a.json)、[两文件增量独审](../artifacts/current47-worker-metadata-incremental2-peer-2aec27ad79c940b694c066f0cefcf6f2.json)及核心12文件封存分别保留；原69秒样本、金融计算和原有负例没有放宽。

目录包含70张表及独立schema条目，共71项。新增来源表使用实际ORM/DDL名称 `market_calendar_collection_receipts`；直接绑定真实模型的回归先红后绿，并验证双方目录同时声称有额外来源数据时仍拒绝。正常产品备份结果校验的70/108/13正例与六个负例另外核对。

## 保留的失败与候选

[八次前置运行记录](../artifacts/current47-worker-maintenance-prior-attempts-20261026.json)保留首轮89失败、派生计数修正、错误表名候选、模型绑定红绿及旧外部断言。中间3867项全绿候选因独审发现假目录与校验器同时写错表名而拒收，原exit `0`不改写。第一次完整后端的唯一失败是仍要求旧46/69的外部测试正例；[原结果](../artifacts/current47-worker-backend-full-first-validation-20261026.json)保持失败，修正后另跑本次完整全绿。

## 下一项

本维护不证明新的数据库、正常API/Worker或浏览器联验。当前0047非空金额同链仍待验：薄parent/TEST Worker child尚未实现；[浏览器草稿](../artifacts/current47-amount-ui-browser-draft-checkpoint-20261026.json)只有18项纯层测试和语法检查，运行入口明确 `INCOMPLETE`，没有启动浏览器。下一步用新TEST双账户、正常API lifespan和当前构建核对四宽完整金额及16份正式下载，完成原件与正常停止核验后再验收；不扩大真实金融许可或完整T18/T19结论。
