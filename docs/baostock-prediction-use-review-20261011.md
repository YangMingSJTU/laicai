# BaoStock 预测用途增量复核

复核时间：2026-10-11 17:44–17:52，Asia/Shanghai。仅访问官方公开资料，不连接行情 socket、不注册账号、不发送邮件、不修改审批或业务历史。这是工程用途范围核查，不是法律意见。

## 结论

个人本地分析的说明不能自动视为正式预测、衍生导出或公开托管的授权。`REAL_PREDICTION_APPROVALS` 和真实预测衍生导出批准继续为空；本轮只完善输入校验与只读展示，不发行真实正式预测，也不新增真实历史补算来代替许可确认。

[官方首页](https://www.baostock.com/mainContent?file=home.md)仍说明匿名免费获取、本地存储分析；[每日更新说明](https://www.baostock.com/mainContent?file=DailyUpdates.md)包含 ETF 日线及均线分析用法。但[用户协议](https://www.baostock.com/agreement)第六章对产品、服务内容及相关衍生作品另有书面许可要求。协议首部主要描述交易技术商城 WEB 端及其著作权产品，现有文字没有清楚界定匿名数据 API 和本地计算输出的适用边界。因此不能仅凭首页或其他用户的策略案例自行提升预测权限。

[免责声明](https://www.baostock.com/disclaimer)还要求用户核验信息、不将其当作投资建议，并保留内容使用及条款更新限制。SDK 开源许可不等于数据和衍生结果的转授权；17:30 入库规则也不证明历史每条数据当时已可取得。

## 复核指纹

官网为动态页面；以下请求直接读取其官方正文 API。摘要覆盖原始响应字节，保留换行，不保存或复制正文全文。

| 官方请求 | 字节数 | SHA-256 |
|---|---:|---|
| `POST /helpdocs/api/markdown/home.md`，空 JSON | 10167 | `6a931ebea4ff858c46cf89e6c8f448b755cceab10071a35265b576ff09545884` |
| `POST /helpdocs/api/markdown/DailyUpdates.md`，空 JSON | 15120 | `ddb5f1e153c44ab0e76cebd4506ff0075def6d8884c7fd1d2cd523e2f75a70c8` |
| `POST /helpdocs/api/markdown/stockKData.md`，空 JSON | 12485 | `2a6db3b24ab21a199aa17bd949dfbe545d3279007bea1664854f9b7c20542aac` |
| `GET /articleMall/api/contract?contract_status=1&contract_type=1` | 17011 | `71bd9741c9fe4617f3370bbcb546330865218986b549ccab5764f5a43ba023fb` |
| `GET /articleMall/api/contract?contract_status=1&contract_type=5` | 2542 | `4172ee9f39f0e33f12be4e84d319fa066a5b48655aa1ea572f6ce905159e9d13` |

用户协议为 `contractId=7 / V1.0.1`，免责声明为 `contractId=11 / V1.0.0`。两者返回的 `createDatetime=1770873415000` 是创建元数据，不据此推定生效日或发布日期。

## 文档漂移与后续动作

本次 `home.md` 指纹不同于[首次接入审核](baostock-source-review.md)；当前正文将 ETF 日/周/月历史范围写为 2005-02-23 起、分钟线写为 2026-01-05 起。项目仅实测和封存 2026-01-05 起的指定日线，不能由新的范围说明追溯扩展已审核输入、历史可用性或 T14 固定切片。旧资料指纹和业务记录保持不变。

正式预测启用前，需要由使用者确认具体适用范围，或向官方公开邮箱 `baostock@163.com` 取得关于匿名 API、个人本地、不公开、不下单、仅派生方向结果的书面说明，再独立记录授权范围、日期和证据。项目不会自行代发邮件或把“自用”当作无限授权。来源若不满足范围，则选择可核验的替代来源，不以关闭门禁兜底。
