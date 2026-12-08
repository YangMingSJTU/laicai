# 当前0033 Worker 原订单确认与一次重启验收

## 有限结论

2026-10-20 **21:07:58–21:08:07（北京时间）**，T18A在新的自有TEST库实际通过：同一当前代码的两个独立Worker进程依次运行，第一进程处理策略与基准的原订单，第二进程完成新健康任务，金融历史保持一致。仅勾T18A，不勾T18持续运行、非空公司行动、估值/比较或当前版备份恢复。

这次使用实际系统UTC确认，准备阶段采用明确合成历史时钟；不是实际提前下单、真实开盘来源或正式模拟许可。设计与安全边界见[方案](current-worker-confirmation-plan-20261020.md)。

## 实际证据

[完整独立回执](../artifacts/current-worker-confirmation-20261020T130758Z-ebf2ae51b2b54a9ea5071777afd61efa/receipt.json)、[启动清单](../artifacts/current-worker-confirmation-20261020T130758Z-ebf2ae51b2b54a9ea5071777afd61efa/manifest.json)、[预先核验身份](../artifacts/current-worker-confirmation-20261020T130758Z-ebf2ae51b2b54a9ea5071777afd61efa/identity.json)和逐阶段progress文件均保留，不复用旧目录或数据库。

- 新库`laicai_test_process_8eb3e74471f4459ea64f28a36dcd9bd3`，OID740135，owner为laicai，从template0正常迁移至0033；53表、67保护触发器均正常。日常库未迁移或切换。
- 准备后双方各一笔原`accepted`订单、费用0、现金100000；策略冻结40000、基准冻结100000。原发布、注册观察、窗口、订单与开盘收据均精确绑定，准备未确认订单。
- 第一次实际Worker PID41528，run `c94898d0d8d0474bb3b42575df92e24b`、PG presence18540；策略确认UTC13:08:03.922499，基准13:08:04.118246，各一条confirm事实及一次成功run/attempt，使用同一原开盘收据。不是直接调用确认服务冒充后台。

| 角色 | 成交份额 | 交易费 | 成交后现金 | 持仓成本 |
| --- | ---: | ---: | ---: | ---: |
| 策略 | 300 | 30 | 69970 | 30030 |
| 独立基准 | 900 | 90 | 9910 | 90090 |

TEST价格为100元/份；预期由独立Decimal核算，未借真实报价。策略revision4→5，基准1→2；暂停策略后原锁定订单仍确认，不撤销或新造订单。

第二次实际Worker PID36632，run `0040180d24644d628b6ab26750e6b93e`、PG presence3608，与首进程不同；各轮消费不同新健康任务，并取得完整13项v3扫描。外采四项均disabled，事故监测也关闭；其他扫描returned不等于非空行动/估值/比较成功。

两次停止及重启后，程序分别完整重放并比较双方账户、原订单、资金/费用、财务事实、绑定、确认run/attempt及策略固定revision的JSON/CSV摘要；全部相等。此次核验的是**策略两种导出**，不是双方四份导出。JSON SHA为`582437c139c36e6d87c9e957f8538ebdab06821b41a872daef5dd604e90b0e5d`，CSV为`2958d8d1d61cce2ac53551fc639d15db771d6c8c4917549128ff138d500ed736`。

## 失败修复与清理

前两次准备失败保留原红回执，不改标绿。首次旧诊断不足，阶段和清理未知；第二次新诊断明确在Instrument flush失败、Worker未启动、清理已确认。原因是合成symbol35字符超过既有32字符上限，已仅将测试token片段20→17；不放宽模型、迁移或保护触发器。

新增3项参数回归遍历真实ORM字符串长度，并核查派生来源/日历/行情ID；[62项夹具测试通过](../artifacts/current-worker-fixture-symbol-offline-20261020.xml)。[诊断工具294项](../artifacts/current-worker-diagnostics-offline-20261020.xml)与此前[614项离线组合](../artifacts/current-worker-confirmation-offline-accepted-20261020.xml)各保留原范围，不相加称为独立测试总量。

最终完整非integration后端[9376通过、1314未选中，59.22秒](../artifacts/current-worker-confirmation-final-backend-20261020.xml)，含此前资料纠偏及后增4项来源诊断、10项进程诊断、3项字段长度回归；仅两个既有框架弃用提示。未选中不计通过，整套离线回归与本次真实进程验收分别记录。Ruff检查/格式通过，无新依赖或生产金融源码变化。

成功流程先停止仅其持有的两个直接子进程、确认连接退出，再核所有权并正常DROP自建库，没有强制断连。21:09:26额外只读核对该名字/OID不存在、随机process测试库总数0，两个测试PID也不存在。该合成库已删除，可由正常夹具重建，不是业务历史备份。

日常API24964/33728、研究Worker42224/40576、Node33476均保持；日常库OID648138仍0033、190条日线、账户/预测/发布/金融事实均0，股票快照及收据全行SHA和原刷新计划与测试前相同，见[只读核对回执](../artifacts/current-worker-confirmation-daily-invariance-20261020.json)。日常Worker仍正常更新运行扫描，不声称整个活跃数据库字节不变。重载的策略阻断仍未解决，不能将此处新TEST进程的成功移作日常新写者装载证明。

## 后续

继续当前版本非空公司行动、双方估值/比较、实际备份恢复及持续多日验收；真实模拟仍需独立开盘、完整行动区间和当前规则来源。本次不部署、不动原库、不放开真实许可。
