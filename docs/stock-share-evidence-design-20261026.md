# 精确股本依据实现补充

承接[两方案与来源边界](stock-share-evidence-plan-20261026.md)，采用独立股本链。本文保留实施分工与原预算；0048实现及[有限正常链验收](acceptance-stock-share-evidence-20261027.md)已完成。prediction的0047独立审计保持原范围，T22实际formal来源与T24完整覆盖继续开放。

## 固定正常来源预算

| 项目 | 固定值 |
| --- | --- |
| 固定HTTP | 仅025董事会决议和2026半报两个既定HTTPS URL；顺序各一次，无重试／重定向／代理／SDK |
| 原PDF | board单份≤1MiB，interim单份≤2MiB，两份原字节合计≤2MiB |
| 页型／解码页 | board必须恰好5页，取1–5；interim必须恰好110页，只取1／4／5／22／23 |
| 所选文本 | 每页1–20,000字符；控制字符只准CR／LF／TAB／FF；页码集合与顺序必须完全匹配 |
| PDF内部边界 | 加密拒绝；strict读取；声明／单流／各解压器输出≤4MiB，解码工作≤16MiB；page tree≤512项／深度8；禁用外部jbig2dec |
| 子进程 | 唯一直接子进程；50秒绝对工作预算，导入前设watchdog；无shell、无继承凭据／代理／数据库环境 |
| 父进程 | 总55秒，含原50秒工作及最多5秒退出核验；协议、准入及退出不另加预算；未知退出隔离，不Kill或猜成功 |
| HTTP每socket | ≤`min(10秒, 原工作截止剩余)`；每块读取前后核截止，64KiB块读取；核实际200／URL／类型／编码／重复关键头／完整长度 |
| IPC／入库载荷 | 单份封闭JSON协议≤4MiB；持久完整批次JSON≤6MiB；原PDF保留base64并重验规范编码／长度／SHA |
| 时钟／登记 | 原UTC字符串最多7位小数，不补位；逐份收取和开始／完成顺序用100ns精度比较；初次登记仍限完成后300秒，历史读按原登记时刻重验 |

预算沿用现有现金链的50／55／5秒生命周期，缩小原字节与协议容量；不修改`moutai_cash_evidence_collection.py:54-56`或`_moutai_cash_evidence_pdf.py:16-21`。

## 新原件与版面核对

仅两份已授权正常HTTP候选在2026-10-26T13:35:12.873049+00:00至13:35:13.523006+00:00保存，工作0.703秒，原Python退出0。实际URL／全部实际响应头、原PDF、原UTC时钟和选页文本在：

`artifacts/stock-share-evidence-source-20261026-10c4da9e92b7450f938ae02bbc5e9e9d/`

| 原件 | 实收字节／SHA256 | 所选原页 |
| --- | --- | --- |
| `board.pdf` | 144231；`3acf8ec31b3b5c6478c85cf4cd8f787ff95c1bf41e39b1b1822bee3a500776e3` | 1–5 |
| `interim.pdf` | 832321；`0e10aa26be46b1cf3cd03f06e834c7fb98d5dd0d661b96f8fddd4af7e846a4f6` | 1／4／5／22／23 |

合计976552字节。收据保留UTC原串；PowerShell的`ConvertFrom-Json`可能自动转本地DateTime，不能把该展示重序列化后称原串。半报原字节与既有研究SHA相同，仍保存本轮新HTTP收据，不覆盖旧研究记录。

新原件另经Poppler重渲染10张页图并逐张目视，与`board-selected-text.json`和`interim-selected-text.json`互核；渲染在上述来源工作之后，不计入0.703秒。五页董事会正文／附件边界完整；半报22页明确“单位：股”，23页明确完成注销，5页财务表总单位为元。报告23页引用的5月28日是021公告披露日，不能把该引用单独解释成注销实际日期。实际注销日期由025的明确句子提供。

扁平提取会丢失22页空白列坐标。本模块仅准入已明示的总股数、正文注销确认及它们的重复值，不把空白发行／送股／转增列变成零事件或完整单位覆盖；列移位、隐藏附款等反例须独立评审。选页以外未解码正文不属于已核全文。

## 第一阶段：仅新增六个文件

| 文件（均为新建） | 责任 |
| --- | --- |
| `backend/src/laicai/market/stock_share_fact_contract.py` | 两类封闭纯事实模型、来源元数据、日精度日期、规范股数字符串与跨来源对账结果；无IO／数据库／collection导入 |
| `backend/src/laicai/market/providers/moutai_share_facts.py` | 025五页严格模板、半报五个选页的完整已审核段落／表结构；提供`parse_cancellation_confirmation`、`parse_report_shares`、`match_share_facts` |
| `backend/src/laicai/market/providers/_moutai_share_evidence_pdf.py` | 两种固定页型的专用有界解码；只接原字节／kind返回固定页集合，不推导财务事实，不改旧解码器 |
| `backend/tests/test_stock_share_fact_contract.py` | 原始字典／模型实例重验、extra、bool／float／非规范股数、日精度、收据时钟和矛盾数量 |
| `backend/tests/test_moutai_share_facts.py` | 纯合成选页回归；重复数字／标题／页码／语义段完整性、计划误升级、单位／报告期／跨来源冲突和未知附款 |
| `backend/tests/test_moutai_share_evidence_pdf.py` | 精确页型／选页、加密、大小、流／文字边界；拒绝其它kind，不依赖忽略的真实PDF供普通CI |

实施前由Root确认这六个准确路径；此阶段不新增collection、CLI、ORM、迁移、路由、Settings或前端，也不接正常存取。不把原件重放叫独立PDF认证：未来父进程重验字节／文本语义，同解码器的新进程重提取属于另一次复核。

纯模型建议股数使用规范十进制整数字符串，正股数范围1至10^15，注销数亦为正；不经float或前端Number。025保留`notice_id`、`meeting_on`、`published_on`、`cancelled_on`、`prior_total_shares`、`cancelled_shares`、`result_total_shares`、`unit=share`及`confirmation_status=reported_completed`。所有字段从正文提取、重复处相等且满足减法，不硬编码输出数字。

半报保留`report_period_start/end`、`prior_as_of`、`prior_total_shares`、`period_end_total_shares`、`unit=share`、`referenced_notice_id/published_on`及`cancellation_status=reported_completed`。第5页总股本原值`.00`仅独立交叉核对22／23页的股数，不做元换股。保留`document_published_on=null`，不从8月目录／上传／收取日期制造历史公开时点。两份各自保留原URL、SHA、大小与UTC收取原串；不添加支付／现金金额或持有人转换事件。

## 后续阶段与必须接线的文件

第二阶段在纯事实审阅通过后再分配，禁止与第一阶段并改。

- **正常采集／冻结批次**：新建`providers/moutai_share_evidence_collection.py`、`providers/_moutai_share_evidence_bootstrap.py`、`providers/_moutai_share_evidence_child.py`及`stock_share_evidence_contract.py`。独立`moutai-share-evidence-collection/v1`／`stock-share-evidence-source/v1`／`semantic/v1`／`receipt/v1`域；语义摘要去除收取时钟，收据绑定完整原批次。闭合JSON、双锚和坏最新边界不借现金合同。
- **正常存取／CLI**：新建`stock_share_evidence_models.py`、`stock_share_evidence_store.py`、`stock_share_evidence_read.py`、`stock_share_evidence_routes.py`、`stock_share_evidence_cli.py`。拟定`collect --display-only`、`LAICAI_STOCK_SHARE_EVIDENCE_ENABLED=1`默认关闭；safe stderr在运行时导入前配置，直接打印丢弃，池关闭witness／session退出／commit确认后才报ID。不跨来源IO持DB会话，不增加Worker任务。
- **迁移**：当前head为`0047_calendar_receipts`，拟新增`0048_stock_share_evidence.py`继承0047，实施前重新核head；两张`stock_share_evidence_snapshots/receipts`。沿用不可变UPDATE／DELETE／TRUNCATE保护、精确身份／双向首收据外键、规范UTC和有限payload；ordinal在原instrument锁内分配，无新sequence，不改变capability。只对新自有TEST库验迁移，不升级个人库。
- **平台必需修改**：`backend/migrations/env.py`注册新ORM；`main.py`挂GET；`platform/config.py`加独立默认关闭开关并加入restore-preview禁采核对；`health.py`增加两表及schema；`local_backup_contract.py`同步schema。`restore_preview.py`和`backup_schedule.py`的禁采开关清单也须包含新开关；`restore_preview_readonly.py`／`restore_preview_http.py`明确新表／只读路由范围，不能悄悄继承旧清单。增加schema会影响平台／备份／恢复边界，须单列回归与实施分工，不只跑股本测试；常规隔离测试不重复请求用户确认。
- **只读GET**：`/api/v1/instruments/XSHG:600519/stock-share-evidence`无参数；健康检查后单RR／READ ONLY事务，回`stock-share-evidence-read/v1`与`projection/v1`。状态仅`not_collected|stored`，投影`purpose=display_only`，保存原快照／最新收据双锚、ordinal、登记／检查／来源时钟。读取无source IO、锁／队列／金融计算；旧收据按原登记重验，坏最新不回旧好头。
- **前端新文件**：`stock-share-evidence-api.ts`、`use-stock-share-evidence.ts`、`StockShareEvidence.tsx`及局部样式和相应测试／fixture。独立查询族`market/stock-share-evidence/real/<id>`，客户端用BigInt复算股数关系与公开语义摘要，不声称复算私有原件；投影给`period_end_total_shares`、`as_of=2026-06-30`、`unit=share`、两份来源及覆盖未核声明，不给当前市值／TTM字段。
- **原页接线**：`StockMarket.tsx:487-499`的股本位置使用独立组件，主显示期末精确股数及明确日期；原舍入股本留在独立来源说明，失败不升级它为精确值。reader在稳定位置，fresh profile未连接不能阻挡；明确profile disabled／403撤回，坏DTO／404清该族，503保留带日期且未确认的旧值，取消晚响应不能复活。复用原同页details，不新增自动采集／页面／滚动所有者。

后续各阶段须新增对应纯回归、PG／正常HTTP／四宽浏览器验收文件；这些不在当前六文件许可范围。既有0045现金、375目录、2025中期确认及旧失败记录不修改。完整股本变化／持有人单位转换、当前总市值、年度现金实际实施与股票TTM继续开放。

本机启动脚本`backend-runtime-check.ps1`／`worker-local-control.ps1`及其当前合同测试也须同步新schema；已有隔离验收脚本中来源开关清单应加入新默认关闭开关，不能从宿主环境意外继承启用。历史artifacts中的固定0047原验收工具保持，不在旧原件上改版。

## 页面接线细化

采用`StockMarketContent`稳定hook位置的唯一reader，将同一结果传给公司卡主值和原说明区；不由两处展示分别读取。把唯一`#stock-company`及原grid移出`batch && response`，财务卡仍按资料条件显示。缺资料时公司卡仅用目录身份并说明未就绪，独立股本仍可读；导航根据独立展示权限保留原公司锚点。公司section、details key、顺序及App滚动所有权保持。

主值显示“期末总股本／完整整数股／截至日期”；原舍入万股和原日期移入`stock.company-notes`，注销确认和两个原来源在同页展开。总市值仍待核，明确报告期股数不能拼接另一日期价格。

共享撤权沿用现有现金边界：page disabled、目录profile明确disabled、实际profile GET 403。profile `not_connected`、空、503、404或坏DTO不撤独立股本。股本自己的403仅撤本族；自身404／坏DTO清本族，503保留原日期并标更新未确认，不扩大为现金撤权。取消晚响应不得撤新reader。

公开投影须给规范整数字符串、报告期末／注销各自日期、完整对账、两来源原元数据与双锚时钟、可重算的公开语义摘要输入、覆盖未核声明；客户端用BigInt核数量，不宣称重验私有PDF。冻结投影后再实施客户端。

必需回归包括fresh not_connected、profile切换不更换公司DOM／reader且仅一次GET、明确撤权及取消晚响应、503保留／坏最新拒绝、Activity和两个observer独立、原company details／fragment／阅读恢复及四宽完整股数／日期／原来源／44px控件。原“空profile没有公司卡”断言须按新独立卡语义更新，不靠删除断言掩盖重复挂载。
