# 选股推荐与本地 AI：第一批实现

2026-12-08，开发分支 `codex/stock-opportunities`，目录 `C:/Users/40144/.codex/worktrees/stock-opportunities/laicai`。

**以下记录保留首批交付时点的范围。** 后续同日已完成[真实上证50、日线与风险字段接入](opportunities-baostock-source-20261208.md)，并继续单独验证受控部署和公网更新；后续进展不把下面原合成证据改称真实来源通过。首批本身没有真实股票池、来源公开用途许可、收益效果或多日运行证据。

## 产品行为

首页为今日机会，另有我的观察、五分钟盯盘、推荐记录、本地AI。最多五个候选，显示推荐依据、入手区间、失效价和数据时间。“没有符合条件的股票”与“资料尚未齐备”分开；不使用样例或零价格替代真实数据。

收藏仅保存身份、名称和首次收藏时间，不提交后端、不创建公共规则、不增加采集。现有监控组件保留。推荐资格必须有原有效报价，并在原期限结束时撤下。历史、收藏、刷新及AI缓存都不能延长资格。

## 独立后端

新增 `market/opportunities_*.py`，采用显式初始化的独立SQLite存储，不迁移或写入旧PostgreSQL。

- `review`绑定独立用途记录与原文；文件摘要只证明记录绑定，不证明许可。不得由输入中的公开字段自批权限。
- `import`按原请求键幂等登记完整输入，需要至少61个完成交易日及下一交易日的日历。风险状态未知、不完整日线或未来信息不补值、不推荐。
- 首版`trend-pullback/v1`使用MA20/60、动量、成交额、波动和回撤；入手区间为MA20的0.99–1.02，失效参考为MA60的0.98。它是可重算的起始规则，未经独立收益验证，排名不代表胜率。
- `watch`每60秒只读固定8062已有结果并保存观察，不启动来源采集。原采集300秒、时差60秒、资格180秒、报价330秒边界保持。
- 仅连续重复观察去重；成功→失败→成功→失败全保留。对原推荐锁存失效，反弹不恢复同一推荐。
- GET最新、最近20次历史及原ID详情均只读/no-store，不初始化存储、不采集、不调用模型。公开读另验公开用途，拒绝TEST事实及坏最新记录，不回退较旧成功。

完整原始输入、排除理由、规则代码摘要及观察保留；容量达到上限明确失败。首版没有收益曲线、5/10/20交易日效果统计或多日稳定性结论。

## 用户本地 AI

仅点击连接或解释才访问本机Ollama。默认11434，11435仅用于受控验证；拒绝任意远程地址、重定向、云模型与自动模型下载。解释前重核模型摘要与本地GGUF信息，输入是原推荐事实，不给模型采集、改规则或下单权限。

IndexedDB保存最多100个收藏，以及最多20份、总计1MiB的AI分析。分析缓存绑定完整输入、规则、模型摘要及提示词版本，全部标为原时点的历史解释。清AI历史保留收藏；事务未完成不称保存成功。浏览器清理数据可能丢失，不默认跨设备同步。模型文件仍由Ollama管理。

[真实连接记录](ollama-connectivity-20261208.md)：原11434拒绝Pages Origin。临时11435仅允许精确Pages来源并关闭云端，在隔离浏览器明确授权后，实际Pages完成tags/show/chat，真实回复“连接成功”。临时实例正常退出，11434未改或重启。这不证明默认访客权限、所有LNA场景、投资分析质量或已上线AI。

## 验证

| 检查 | 实际结果 |
| --- | --- |
| 后端与桥回归 | 100 passed：40选股、12应用接线、48桥；保留两个既有依赖deprecation warning |
| 前端与旧公开盯盘 | 66 passed，默认两个worker，原期限未放宽 |
| 静态与构建 | TypeScript、相关ESLint/Ruff及公共构建边界通过；没有新增依赖/迁移 |
| 独立CLI | 新TEST库15个原子进程exit0：导入、幂等、成功/失败观察、历史/导出及只读不改文件 |
| 浏览器 | 1440/1024/768/390四宽通过；88份实际成功正文重开核对；browser与自有服务正常关闭 |
| 真IndexedDB | 刷新保留收藏/AI历史，清AI不删收藏，无自动模型请求，无个人内容发往后端 |
| 真Ollama | 独立实际Pages→本地临时实例推理通过，与页面mock证据分开 |

页面的候选和模型回复为闭合测试DTO，不能计作真实市场或真实模型结果；公开DTO格式使用`TEST趋势`名称，没有登记为真实研究输入。后端合成资料使用`TEST:`身份及独立TEST库。不得把测试公开资格字段视作实际来源许可。

原件与截图：

- [新工作树CLI结果](../.local/opportunities-test-cli-20261208/6f1c7a3afb8248ffbc785cbed7caea45/result.json)
- [四宽与缓存结果](../artifacts/opportunities-browser-20261208-final/proof.json)
- [桌面首页](../artifacts/opportunities-browser-20261208-final/home-1440.png)、[手机首页](../artifacts/opportunities-browser-20261208-final/home-390.png)
- [真实Ollama](../artifacts/ollama-authorized-chat-20261208-7a6e5381/proof.json)、[原正常停止](../.local/ollama-browser-temporary-20261208/7a6e5381/launch-result.json)。这两项是D目录原件的字节副本，原路径/进程身份未重标。

首次迁移后页面脚本因父artifacts目录缺失退出1，未启动浏览器；补创建父目录、仍拒绝覆盖叶目录后新运行通过。前期ESLint/Ruff失败与修后通过分开，未提高超时或删除断言。

## 保护原运行目录

初始开发改动使D工作区的源码指纹暂时不匹配正式部署。确认正式bootstrap确实绑定D后，逐文件核对复制3466文件到本工作树，恢复D仅本轮修改的六个旧文件及环境示例三行，移除已备份的30个新增文件。

D指纹恢复为`bab31d304a8369c944c447da34d82b7748aa1d49801f443c2977ecc1394e7b12`。独立只读复核通过正式deployment/bridge current准入、任务文件与依赖摘要、9个原进程身份及5个监听。11:31原8062仍ready，最近自然采集11:29:15，300/60秒保持。未操作正式服务、数据库或任务，未发布Pages；不是异常恢复/整机重启验收。

[恢复独立审计原件](D:/GitHub/laicai/.local/opportunities-restoration-audit-20261208/74f7256d1ba644dda070d28a166ffbe6/result.json)，SHA256 `f776db04fa354d9167acaaed77b6def8bbccb42cb90cbf4a00f880732ed47553`。开发副本有独立Python环境，前端依赖复用已锁定node_modules junction，产品源码独立。后续开发必须使用本工作树，不能直接覆盖正式源码。

## 上线仍缺的工作

1. 真实50–100只股票池、日线、当期身份风险/日历的采集适配及用途核验。现在只有严格导入，没有内置已批准真实资料。
2. 扩展候选股票的五分钟采集合同。正式来源仍只有600519和510300；未覆盖股票只能等待报价。
3. 受控部署显式绑定`opportunities_root`和持续观察进程。当前managed `safe_settings`不继承这个环境字段，只改环境变量不会启用8062的新功能。
4. 完成真实输入的正常API/页面验收，再更新只读桥和Pages；本轮未用未配置首页替换原可用网页。
5. 独立历史时段的效果验证、自然跨交易日及完整收益复盘。

开发命令从本工作树执行，不得指向原日常数据或复用既有TEST目录：

```powershell
backend/.venv/Scripts/python.exe -m laicai.market.opportunities_cli schema
backend/.venv/Scripts/python.exe scripts/opportunities_verify.py --run
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_opportunities.py backend/tests/test_opportunities_app_wiring.py scripts/test_opportunities_public_bridge.py scripts/test_public_monitor_bridge.py -q
npm --prefix frontend test -- src/opportunities src/local-ai src/public-monitor
```

普通独立应用以启动时`LAICAI_OPPORTUNITIES_ROOT`绑定已准备目录；HTTP默认只公开可用资料。`watch --root <已核实目录>`只读已存监控，不采集日线或扩股票池，未安装为正式任务。
