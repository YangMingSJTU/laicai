# 600519盘后日线展示来源复核

本次复核仅为个人本机展示的 `XSHG:600519` 日线，不开放研究、预测、模拟、财务入账或公开再分发。固定来源为 `baostock-600519-daily-display/v1`，规范化版本为 `600519-daily-display/v1`；不修改 ETF 来源或研究审批表。

## 官方正文与真实时点

2026-10-20 23:49:15.718432 至 23:50:09.009444 UTC（北京时间10-21）进行有界官方读取，未运行 BaoStock SDK、采集器、数据库或 Worker。官方 `POST /helpdocs/api/markdown/<文件名>` 返回原始 UTF-8 `text/plain`，下表哈希覆盖正文原字节，不是网页壳或 JSON 重编码。首次工具尝试误按 JSON 解析，未作为来源成功；随后按原字节重新核对。

| 正文                                                                     |  字节 | 原始 SHA-256                                                       | 本次确认结束 UTC |
| ------------------------------------------------------------------------ | ----: | ------------------------------------------------------------------ | ---------------- |
| [home.md](https://www.baostock.com/mainContent?file=home.md)             | 10167 | `6a931ebea4ff858c46cf89e6c8f448b755cceab10071a35265b576ff09545884` | 23:49:46.007092  |
| [stockKData.md](https://www.baostock.com/mainContent?file=stockKData.md) | 12485 | `2a6db3b24ab21a199aa17bd949dfbe545d3279007bea1664854f9b7c20542aac` | 23:50:08.585747  |
| [stockBasic.md](https://www.baostock.com/mainContent?file=stockBasic.md) |  2114 | `f8d5ba4ff8f3f664dc7f3fa8205a03e7827aa025044f16e4aa41aa5d3f0f70c8` | 23:50:08.664990  |

`REVIEWED_AT` 使用上述复核结束时刻。文档正文不全文复制；规则和哈希组成代码中的独立 `REVIEW_HASH`。本轮没有重新取得600519行情，实际身份和完整成员仍须由正常采集验收。

## 固定口径

身份要求 `sh.600519/type=1/status=1`、上市日期与名称一致。查询固定2026全年交易日历，以及2026-01-05至父采集启动时刻最近17:30已完成的自然日期；周末允许作为请求终点，由独立全年日历核对实际交易成员，不从返回价格推日历或外推2027年。

日线固定11字段：`date/code/open/high/low/close/preclose/volume/amount/adjustflag/tradestatus`。价格为元/股，成交量为股，不乘100；成交额为人民币元，不能混用资料中的换手率。只接受 `adjustflag=3` 不复权。停牌行保留原状态，OHLC须与前收一致、量额为0；缺行不补价。17:30是盘后完成规则，不是逐条上游发布时间；实际收取时刻由父进程记录，原发布时间未知。

## 用途与传输边界

首页支持免费获取与本地分析；不能从 SDK 软件许可推导数据转授权利。本次 [用户协议](https://www.baostock.com/agreement)、[免责声明](https://www.baostock.com/disclaimer)、[访问规则](https://www.baostock.com/blacklist) 三个 GET 均只得到8086字节 JavaScript 壳，SHA256均为 `8806d51df625bdc24066e2e6b2659615ed3d6eeb5fe29dafc434bd938f4c8674`，不能当作法律正文已重新核实。用途保持更窄的本机展示，不据此批准托管、导出、商业使用或金融用途；既有用途限制保留。

直接基础解释器 `-I -S -X utf8` 运行固定 bootstrap，仅加载已安装包目录及本项目固定代码，不执行 `.pth`。匿名 SDK 子进程持有本机共享串行锁，先关闭 socket 再正常解锁；父进程45秒总预算含最后5秒退出确认，临时文件输出限2MiB。退出不明则保留内部进程句柄并隔离本父进程的后续采集，不能静默解锁后重开连接。错误只返回封闭代码；环境不传数据库 URL、代理、API key 或用户凭据。

本记录不证明实际行情采集成功、日常自动刷新或 T24 总体完成。实现范围与后续见[日线方案](stock-daily-display-plan-20261021.md)。
