# BaoStock ETF 日线接入审核

审核与实际验证日期：2026-10-11。范围为个人本地研究使用的 `XSHG:510300` 日线、证券身份和 2026 年交易日历；本记录更新了旧数据源调查中“BaoStock ETF 覆盖未验证”的状态。

## 接入结论与范围

官方首页明确说明免费、无需注册，并支持下载数据到本地分析；ETF 接口示例也包含本地 CSV 保存。本项目据此将免费公开接口用于自用研究、留存和本地页面展示。公开网站部署、数据再分发和商业使用未在本轮审核范围内；网站内容的复制与商业使用条件仍见[免责声明](https://www.baostock.com/disclaimer)，不能从 SDK 软件许可推导数据转授权限。[平台说明](https://www.baostock.com/mainContent?file=home.md)、[ETF API 示例](https://www.baostock.com/mainContent?file=DailyUpdates.md)

注册标识为 `source_id=baostock-etf-daily-v1`、`normalization_version=baostock-etf-daily/v1`、`calendar_id=baostock-xshg-2026`。本项目**已实测并审定的 ETF 历史覆盖从 2026-01-05 开始**，不代表完整上游覆盖。[覆盖说明](https://www.baostock.com/mainContent?file=home.md)、[ETF 增加记录](https://www.baostock.com/mainContent?file=modifyRecord.md)

当日稍后的[预测用途增量复核](baostock-prediction-use-review-20261011.md)发现首页范围说明和指纹漂移，并补查用户协议的衍生用途条款。旧指纹与封存覆盖不改写；正式预测、衍生导出和公开托管不能继承本次日线接入结论，仍需独立用途确认。

## 数据口径与完成规则

固定调用 `query_history_k_data_plus("sh.510300", ..., frequency="d", adjustflag="3")`，接收九字段 `date,code,open,high,low,close,volume,amount,adjustflag`。

| 字段 | 本项目口径 |
|---|---|
| `date` / `code` | 上海交易日期 / 固定 `sh.510300`，不得接受其他证券 |
| `open,high,low,close` | 人民币元，原始十进制字符串转 Decimal |
| `volume` | 官方字段单位统一写“股”；对 ETF 作为原始份额数量存储，**不乘 100** |
| `amount` | 人民币元，不换算成万元或千元 |
| `adjustflag` | 仅接受 `3`（不复权） |

口径依据：[历史行情字段](https://www.baostock.com/mainContent?file=stockKData.md)、[ETF 每日行情字段](https://www.baostock.com/mainContent?file=DailyUpdates.md)。不以成交额除以成交量推算字段单位，也不从空字段推断零值。

官方规则为交易日 **17:30（Asia/Shanghai）完成日 K 入库**。适配器在此之前拒绝发布；`completed_at` 按这一规则记录，`received_at` 和批次 cutoff 保留实际取得时间，未知的逐条上游发布时间保持为空。17:30 表示日线可用规则，不保证历史价格永久不变；官方已有历史修订记录，重新取得的变化必须保留修订，不覆盖既有观察。[更新时间](https://www.baostock.com/mainContent?file=home.md)、[数据修订记录](https://www.baostock.com/mainContent?file=modifyRecord.md)

## 实际串行验收

使用锁定的 `baostock==0.9.4`，先取得 metadata，连接关闭后再取得 bars；每个调用父进程硬限时 25 秒、子进程 socket 限时 8 秒。没有注册、API_KEY、VIP 或数据库写入。

| 请求 | 实际返回 |
|---|---|
| metadata：2026-01-01—12-31 | 证券名“华泰柏瑞沪深300ETF”，`type=5`（ETF）、`status=1`、上市日 2012-05-28；365 个自然日、242 个交易日；3.609 秒 |
| bars：2026-01-05—10-09 | 183 条有序日线，首末日期均匹配；2.110 秒 |
| 首日 OHLC | 2026-01-05：4.7830 / 4.8480 / 4.7800 / 4.8440 |
| 末日 OHLC / 量额 | 2026-10-09：4.3690 / 4.4000 / 4.3090 / 4.3850；1,276,733,125 份 / 5,564,821,743 元 |

证券类型定义见[证券基本资料](https://www.baostock.com/mainContent?file=stockBasic.md)。本次原始返回只存在于已结束的验收进程内；没有保存行情、metadata 原文或含凭据的 artifacts。后续实际集成应重新取得数据并保存实际 receipt 时间，不能把本次摘要当作新的原始响应。

验收 SHA-256 使用 UTF-8、排序键和紧凑 JSON（`sort_keys=True, separators=(",", ":")`）：

- **整个 metadata 对象** `{basic,calendar}`，`ensure_ascii=False`：`7ebc40beaa366809dc50de22e7f4236032c61c7ff3ede552ab8bae0ee0f7bbaf`。
- **bars 行列表**，`ensure_ascii=False`：`a918d289a8f7e23838e705bff5a57203f7eb75258d68bbaf6018aaa6a8daa0f3`。
- **仅 calendar 行列表**，本项目 `digest(rows)` / `ensure_ascii=True`：`d92e18f9a98c67452d1017495ceb1afb620477421e6e1e853dad9fa185f6047b`。日历字段只有 ASCII，此处两个 ensure_ascii 选项不影响摘要。

日历依据为[SSE 2026 全年休市安排](https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml)，原始公告 SHA-256 为 `4e260b815ce1309175ed994e6490a4ccd51b998a5f92bcdc41cec00fc6823dc7`。本轮在不重新连接 BaoStock 的情况下，从审核后的七段休市规则独立重建全年日历，与实际 basic 身份组合后得到**完全相同的 whole-metadata 摘要**；因此 `7ebc…` 与 `d92e…` 的差异来自摘要对象范围，不是日期差异。不得用行情日期反推日历，也不得外推 2027 年。

## 访问与工程约束

使用 SDK 免费公开节点 `public-api.baostock.com:10030`，保持匿名默认会话。官方访问规则要求每日 API 请求不超过 5 万次且禁止并发连接；本项目采用跨本机进程的串行文件锁，先终止并回收超时子进程再释放锁。[访问规则](https://www.baostock.com/blacklist)

SDK 放在 `python -I` 独立子进程中，仅继承操作系统、临时目录和语言相关环境，屏蔽 SDK 输出、限制响应大小；错误向上只返回固定原因。日历过期、未知年度、证券/复权标识不符、量价异常或任何应有交易日缺失均拒绝发布。SDK 可能在分页接收失败时保留成功码，因此独立检查**请求起点到判断日的完整日历区间**，包括历史前段；没有排序补齐或采样值替代。

此次适配器验收为 59 项离线测试及 Ruff 通过。它没有审核 ETF 分红、拆合、其他公司行动、执行交易规则及其历史有效期，不能据日线接通开放正式模拟。

## 官方资料指纹

下列文档于 2026-10-11 从官方 `POST /helpdocs/api/markdown/<文件名>`（空 JSON body）重新取得；摘要覆盖返回的原始 UTF-8 Markdown 字节，保留换行。只记录审核结论和指纹，不复制官方文档全文。

| 官方页面 | SHA-256 |
|---|---|
| [home.md](https://www.baostock.com/mainContent?file=home.md) | `4c36406af64644cb97110bb5bb399db40011915cf3673c983099e9a1c068bd1e` |
| [stockKData.md](https://www.baostock.com/mainContent?file=stockKData.md) | `2a6db3b24ab21a199aa17bd949dfbe545d3279007bea1664854f9b7c20542aac` |
| [DailyUpdates.md](https://www.baostock.com/mainContent?file=DailyUpdates.md) | `ddb5f1e153c44ab0e76cebd4506ff0075def6d8884c7fd1d2cd523e2f75a70c8` |
| [StockBasicInfoAPI.md](https://www.baostock.com/mainContent?file=StockBasicInfoAPI.md) | `91776c0baa6cb59c1d597f08d46e63c38c2365f2d68b05b63437963e7c6612c3` |
| [stockBasic.md](https://www.baostock.com/mainContent?file=stockBasic.md) | `f8d5ba4ff8f3f664dc7f3fa8205a03e7827aa025044f16e4aa41aa5d3f0f70c8` |
| [modifyRecord.md](https://www.baostock.com/mainContent?file=modifyRecord.md) | `3c6a08854e08356f7c3a7f05a153374c314e300845e21fc2dd516b3f6eca0912` |
| [localdatafactorInfo.md](https://www.baostock.com/mainContent?file=localdatafactorInfo.md) | `6cea6149e476d5e3d41ac1d470b9aed4ccd782680ebda2af3489871afade9066` |

免责声明于本轮读取到 `contractId=11`、`V1.0.0`（官方 `GET /articleMall/api/contract?contract_status=1&contract_type=5`）。访问规则由当日官网页面的公开前端资源复核，不查询其他用户的访问记录。SDK 版本及 wheel SHA-256 可查 [PyPI](https://pypi.org/project/baostock/)：`0bf71c6069ab5890ff3596632f9c3f8f1fbc6bfcac582c2f9d6a5c11ab2cfaf8`；软件发行包摘要与行情/资料摘要用途不同。
