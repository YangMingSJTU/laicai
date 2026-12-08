# 三个正式命令行入口安全输出有限验收

2026-10-22，业务迁移、ETF公告采集、研究数据集登记已增加局部安全外壳。三个命令保持原成功格式，参数和运行异常不回显私密输入；数据集成功ID只在事务、会话退出及engine清理确认后输出。范围与取舍见[方案](formal-cli-safety-plan-20261022.md)。专项及完整非集成回归通过，未连接真实业务资源。

## 命令与业务边界

| 入口 | 成功输出与保留行为 | 失败语义 |
| --- | --- | --- |
| `python -m laicai.platform.migrate` | 原固定成功句；业务`main()`仍可直接调用，不读argv或配置日志 | CLI静态JSON；迁移与队列两阶段，未知不称整体回滚，普通失败exit1、打断exit130 |
| `python -m laicai.market.distribution_collection --once` | 原dict repr，busy／not_due／waiting／published均原exit0 | 参数／关闭gate为exit2；运行或清理未确认为exit1，原unknown不被次级清理覆盖 |
| `python -m laicai.research.backtests.baostock_dataset --context <view_context.id>` | 原单行64位小写hex ID，提交及清理前无成功输出 | 配置失败exit1、参数exit2；数据库工作、清理或结果输出未确认exit3，不声称已回滚 |

迁移原SQL／顺序、公告原锁／调度／来源／metadata、数据集原构建与登记函数保持。公告waiting只是命令正常返回的受控原因，不代表采集成功或金融许可。帮助／坏参数先于运行依赖，既不访问DB也不调用来源。

## 输出和清理

仅CLI安装既有安全stderr sink，库导入／业务直调不安装全局日志。正常`-m`依赖导入也位于安全边界后；数据集顶端薄壳在准入后导入同一canonical转换模块，不建立第二套计算实现。

日志不格式化原异常、SQL、URL或任意`error.code`。运行依赖、业务和清理段的直接Python stdout／stderr写入丢弃到无存储sink，安全logger仍持原stderr；最终合法结果或静态JSON在重定向退出后输出。它不封装任意OS文件描述符、子进程或未来自行安装的输出handler。

公告及数据集清理观察真实SQLAlchemy Pool／InstanceLogger的ERROR诊断，能拒绝被dispose吞掉的连接关闭异常；不能只凭dispose未抛错判成功。旧未知结果优先于次级清理失败；提交与会话关闭错误均无成功dataset ID。

## 离线验证

新增220项＝迁移36＋公告132＋数据集43＋fresh解释器准入9。分别覆盖参数、导入、缺配置、engine、业务、commit、会话／pool关闭、任意异常code、不可打印异常、私密canary、直接print及全局日志恢复。真实QueuePool使用假Connection，无DB。

- [迁移最终XML](../artifacts/migrate-cli-offline-final-20261022.xml)：87通过＝36新CLI＋6迁移头＋15资料CLI＋30安全日志，1.09秒。
- [公告最终XML](../artifacts/distribution-collection-cli-final-20261022.xml)：176通过＝132新CLI＋29原调度／发布＋15资料CLI，1.26秒。
- [数据集最终XML](../artifacts/formal-cli-dataset-final3-20261022.xml)：88通过＝43新CLI＋45原转换，0.71秒。
- [fresh准入XML](../artifacts/formal-cli-fresh-admission-20261022.xml)：9通过，2.33秒；格式后亦纳入完整回归。

这些组合有重叠，不相加称完整后端通过数。fresh用新Python进程、空临时cwd和白名单环境，不继承LAICAI／PG／home配置，只运行各入口help、坏argv和未配置／关闭gate；不是实际迁移、登记或采集成功。测试完整恢复logger、warnings和hooks；独立只读复核未发现确定阻断。

原迁移红测19失败／1通过保留。数据集首候选74通过／2失败，是新测试错误禁止合法受控INFO日志；公告首候选160通过／1失败，是新测试把多条闭合JSON日志当单JSON读取。均保留原XML，修正测试协议模型，未放宽业务断言、超时或清理要求。

## 完整后端回归

原49324执行终态exit0，202.93秒：[最终XML](../artifacts/formal-cli-backend-final-20261022.xml)16860通过、零失败／错误／跳过，1413个integration未选中不计通过；220项新增逐节点确认含于全量。XML suite时间202.726秒，与控制台计时口径分开。SHA `05d8f7e483fcfb57bf6cb8430d1675cba4b3b5cbc4743dbccf233056fdc37acb`。

命令为`backend/.venv/Scripts/python.exe -m pytest backend/tests -m 'not integration' -q --tb=short -o addopts= --junitxml=artifacts/formal-cli-backend-final-20261022.xml`。原测试期限未改；两条依赖弃用警告保留（Starlette TestClient的httpx及AnyIO BlockingPortal别名），不通过升级依赖消除。七个新增／修改Python文件Ruff与格式检查通过，git diff检查通过；本单元无前端变化，不把前轮UI测试重标为本轮执行。

## 源码与范围

生产仅三个入口，新增四个测试文件，无新依赖／迁移／金融合同或UI改动。冻结入口SHA256：

- migrate：`3cca7a85d9f9c01c7f7fb0d99c0029a5963486c7f11536592b9bfeb5ac84a157`。
- distribution：`6287f7fb056923678f515f92304cdf68781fd67f6ccc45cd2d0707d790cd2069`。
- dataset：`ddb9eca5aacf497300f4fb08a8d90bf5d4b53008de01792d15177699ae30ec95`。

这些入口不在原账户／估值／比较／回测计算manifest中；整体backend runtime源码指纹会改变，不沿用旧服务身份。13:45:44.0140482Z[原生只读核验](../artifacts/formal-cli-resource-final-20261022.json)与前一模块[资源记录](../artifacts/incident-pagination-service-resource-final-20261022.json)的六个日常PID／七位UTC启动时点／路径及8000／5173／15432监听映射精确一致，4174／8046无监听；进程身份不代表自然运行数据库全指纹静止。

本轮未连接业务库、执行DDL／采集、启动服务或切换日常0033。真实提交／迁移／来源退出及持续运行不由离线替身证明；全独立脚本、持久安全审计、TLS／登录／密钥轮换及T20整体仍另验。

## 后续实际迁移发现与修复

同日[全部区间验收](acceptance-market-all-range-20261022.md)首次真正调用迁移CLI时，发现延迟映射错误地把`command`视为Alembic父包已存在属性。原离线假导入及fresh准入没有覆盖实际运行依赖装载，因此上面的16860和九例不升级为DDL证明。现改为显式导入`alembic.command`，migrate当前SHA为`4a937bc8657e881b3cbd6c6320f0a1a0986218116e2bb9825115a8fc93524045`，其余两个入口未改。

新增fresh实际依赖导入回归，恢复旧映射取得`import_command/ATTRIBUTE_ERROR`目标红；76项兼容组合通过。随后新的自有TEST库正常CLI迁移至0040、完成400→401条历史测试发布及20份实际HTTP读取后正常退出并清理。失败候选和原版本证据仍保留；不外推真实公告采集、数据集登记、多日或日常0033已经切换。
