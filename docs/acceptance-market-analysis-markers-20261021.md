# MKT-03B 列表分析标记验收

## 结论与边界

当前0040的分析标记有限单元通过。市场／自选目录行显示“注册发布N”和固定MA原状态／判断日；详细口径、原时点与完整锚点在本页展开。注册发布不等于在线数，固定MA不加入发布数；股票不因已有日线取得MA资格。分析失败不撤掉报价、阻断星标或污染所选详情。

采用独立有界只读接口，见[合同](market-analysis-markers.md)及[方案](market-list-summaries-plan-20261021.md)。无迁移、依赖、新来源或金融许可变化。A报价与B分析均已交付，MKT-03按当前配置两品种完成；不等于完整T19、UX-01、持续运行或性能目标通过。日常0033及其API／Worker未切换。

## 离线与全量回归

- 新后端合同／读取／路由86项；含原报价、总览等兼容组合395 passed，见`artifacts/market-analysis-markers-backend-offline-final-20261021.xml`。主代理另复跑86 passed，见`market-analysis-markers-root-unit-final2-20261021.xml`，不相加。
- 后端非integration全量快照16,561 passed／1,411 deselected，634.46s，见`market-analysis-markers-backend-full-first-20261021.xml`。之后新增正常服务伴随校验18 passed／1 deselected，见`market-analysis-markers-service-root-final-20261021.xml`；不冒称同一轮全量。
- 前端合同／生命周期／组件及发布失效组合115 passed，见`market-analysis-markers-ui-contract-final-20261021.xml`。原报价与新标记组件另17 passed，见`market-analysis-markers-scope-settle-final-20261021.xml`。
- 最终前端全量5,037 passed／12条件skipped，316.11s，见`market-analysis-markers-frontend-full-single-20261021.xml`。生产build、ESLint、严格TypeScript及相关Ruff／格式检查通过。主JS 987.41kB、gzip 279.50kB的构建警告仍存在，不推定首屏或P95达标。

首轮全量有54失败，限制两个worker后仍6失败；两份原XML保留。后者5项为既有平台历史测试的5秒超时，原阈值不变、单独串行51项通过；另1项是原报价测试等到已成立的请求数、未等搜索结束就查星标。仅修测试同步为等待实际可用按钮，生产逻辑和断言要求未放宽，再完成上述单worker全量。不能把最初全部失败统称资源问题。

## 实际PG与离线四宽

八个新自有随机TEST库均正常迁移到0040；实际TestClient HTTP 8 passed、47.61s，见`artifacts/market-analysis-markers-http-pg-first-20261021.xml`。覆盖v1/v2分计、归档／暂停／停止／禁用、缺登记、坏最新与未来归档元数据、20／200／201容量、非法查询和真实身份仅元数据登记。20与200候选各18条保存SQL；归档占候选容量，201明确拒绝，不截断给总数。

合成ETF旧formal之后的最新12样本backfill保留“样本不足”，不回旧好信号；独立报价仍合法可读。每次GET前后62表／91保护／13序列逻辑指纹保持，无金融读取、源IO或队列写入。此项不证明真实ETF来源采集。

实际dist离线四宽1440／1024／390／305共4 passed、55.90s、零重试；目录`artifacts/market-analysis-markers-built-20261021T055812Z-d886fd4186694901a11fc50e19b45b3a`。验证A/B故障与撤回互不影响、503旧值未核、403后失败不复活、容量错误不变零、同页展开及隐藏暂停。65秒快进为明确测试时钟，不是自然TTL等待。16张图已逐张查看；完整数值／hash换行、44px独立星标、无横溢。305为工程宽度，不声称手机两行全在首屏。

## 正常API到实际页面

`artifacts/market-analysis-markers-normal-service-first-20261021.xml`：1实际流程passed、46.43s，内部四浏览器项目全部通过、零重试。工件目录为`artifacts/market-analysis-markers-service-20261021T060647Z-92ada44f4296401d9a4f93f205b54789`，终态合同`market-analysis-markers-service-acceptance/v1`。

另建自有TEST库，用正常业务流程登记真实ETF的v1/v2/v3、暂停一个并归档一个；正常8046 API和实际dist显示注册发布2、股票0，ETF固定MA未采集、股票不适用。所有来源门关闭，无Worker、OHLC、账户或真实模拟。两项报价诚实为未采集／null，不用样本填空；A此前真实190行报价链保留[原验收](acceptance-market-summaries-20261021.md)，不重标为本轮来源成功。

浏览器实际GET的原bytes／base64／SHA／时窗绑定分析、报价、目录和runtime，静态资产匹配当前dist；无造响应、测试时钟或请求捷径。折叠不读，展开各一次，搜索不重下整批。8张正常／展开图已逐张查看，主次与原页阅读保持；正常元数据链不包含非空MA页面证据，后者由上述PG及合成四宽分别覆盖。

## 清理与独立复核

正常流程确认精确API句柄退出、浏览器Job后代清空，停止后完整62表／保护／序列指纹相同。自身lease清理库`laicai_test_process_0507b8e7d79840648c410b94faeaff3c`、OID`1178199`；另外八个PG库按各自lease清理。未知退出仍保留库，不强制断开会话。

独立原工件、生产实现、资源与日常精确进程身份的复核见`artifacts/market-analysis-markers-independent-review-20261021.md`。其前段06:03:31Z确认八PG库／OID无登记、会话0及4174关闭；正常链追加段06:14:43Z确认第九库／OID无登记、会话0、原API根／监听进程退出及8046关闭，日常六进程精确创建时点和可执行文件仍一致。另独立重核20份正常浏览器原HTTP、8PNG、当前源指纹和10项dist；35份原工件复核前后hash不变，无阻断。不把日常自然变化的业务库指纹称为固定，不借本轮测试重载或升级日常0033。
