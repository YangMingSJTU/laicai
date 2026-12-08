# 每日备份计划与设置状态验收

## 当前范围

实现T20的独立本机计划模块，方案见[daily-backup-schedule-plan.md](daily-backup-schedule-plan.md)。不将本有限模块计作自然03:00、多日运行、完整财务恢复、凭据轮换或T20／T19整体通过；日常0033、原API／Worker和真实模拟许可不变。

计划CLI提供 `plan/install/status/remove/run`，独立私密根保存当前用户DPAPI密文、固定源身份和代码／锁／构建指纹。Windows任务以登录会话、最低权限每日03:00调用有限备份；无自动失败重试或强制停止。解释器使用同一虚拟环境的pythonw，无控制台依赖。移除不删除归档或凭据，活动／排队任务拒绝移除，未知保留。

原备份写者增加可选 `expected_source`：在原held source_snapshot内、任何stage/dump之前匹配实际数据库身份、角色、结构及PG版本，默认既有调用保持。工作区／解释器／当前用户／实际计划目录与原XML必须一致；复制私密目录也不能控制旧目录的任务。

设置新增独立只读 `GET /api/v1/backup-schedule`，不接受浏览器路径，不解密、连DB、备份、恢复、清理或初始化。点击才读，关闭取消，失败清旧事实；计划、系统下次时点、最近处理和已核归档记录分开。`toc_only`不表示本次重验或恢复成功；已有归档不掩盖后来的未知。只有原PID／出生时钟／镜像／父PID的活进程证明才能显示运行，缺结束回执且进程未证实为未知，保留原时钟。

## 工程验证

- 后端完整非integration：23997通过／5跳过／1483未选，原97565→e6dfb6退出0，354.56秒。跳过为Windows上三项Unix权限测试及两项显式来源进程测试，不算真实运行通过。
- 前端完整：8634通过／26条件跳过，237文件通过／15条件跳过；原1444→6a3db4退出0，246.67秒。构建、ESLint与Prettier正常退出。
- 新source绑定17项及旧service／contract／CLI／database组合437通过；计划协调器最终34项、Windows适配最终90项、CLI／路由35项组合159通过。完整回归之后的异常码与目录绑定收尾另有当前159项组合及4项根／SID／路径负控通过，计数重叠不相加，不将全量旧输入改标为这些后续源的逐项执行。
- Pythonw的stdout/stderr同时为None时，CLI仍保原正常／未知退出码。所有壳测试隔离全局日志设置，原直接输出和任意异常不进入JSON协议。
- 新设置卡片270项定向包含新137项、旧运行诊断及App回归；初挂零GET、失权／坏DTO撤下、迟到响应／卸载取消、未知空结束时间与下次时点不重算分别验证。DOM测试不代替真实浏览器几何。

完整回归记录为 `artifacts/backup-schedule-backend-full-20261025.xml` 与 `backup-schedule-frontend-full-20261025.xml`。后续源的闭合异常码／目录绑定分别由159项组合及4项负控覆盖；新浏览器原生参数／有界副本23项、新联验工具最终71项通过，1资源默认skip不计实际运行。各范围重叠，不合计为新全量。

## 独立Windows探针

原ff5e52退出0：真实CurrentUser DPAPI对纯合成字节加解密往返、随机不存在任务只读查询通过；未创建任务、未连接数据库。密文262字节，不记录原输入或真实凭据。

首次真实注册探针 `backup-schedule-task-probe-13b7282857dd44f89311f67c09207ff7` 原4b0050退出1并保持unknown。任务实际注册为ready，但Windows省略默认 `RunLevel=LeastPrivilege`，原校验器错误要求该字段显式存在。该任务未执行、未触及数据库；只修默认值归一化，显式升权／额外动作／触发器／权限仍拒绝。修复90项纯回归及原保存XML重放分别通过，不改原失败。

原unknown回执SHA `1eb8cbdba9853d18cd18603fe74f0de9ac219ac912df56ef5b8595ef6798cd59` 不变。根另行重新取得精确任务、从原字段重建XML并匹配原SHA，再正常移除；原ab4df2退出0，`post-unknown-independent-remove.json`证实任务已不存在。该后续删除不补造原探针成功，也不证明任务曾生成备份。

## 正常链的原未确认结果

首次完整父 `backup-schedule-pg-cluster-40abe15ff1cc478fb5b46646454ea605`、子 `backup-schedule-normal-1af61ee4406643e687950d199c56a3c0` 原44527→0920d7退出1，保持unknown。两次真实任务、API双原生退出、四宽4项、归档与69／106／13恢复均先通过；清理前内存receipt与重开JSON严格相等失败。原API fingerprint包含触发器、序列定义／状态的嵌套tuple，落盘为list，不能直接宣称整轮通过。

仅在新验收器的两份API fingerprint采集边界转换为JSON原生结构，原比较、body/hash与旧生产helper不改。回归先红再绿，保留±64bit精确整数并拒绝float／NaN／bytes／非字符串键。清理前旧证据的后置只读重放通过不改变unknown。

原任务已正常移除、两次任务各双原生句柄0及API双原生0均有原证据。根另行确认两个TEST库六字段、实际系统标识和物理目录，原f5a330退出0完成PG smart stop及独立native0；两个库、计划、归档和凭据保留。原父SHA `7ded38fb6cc359b83600bfda6d0542a422af5a10b463232d6898ff5e1335c1a5`、子SHA `040a38c26bc4dea92803250968b7ad0374857b0e96d3ff9771596f88e4fb9613` 不变，原PG exitnull仍不改。后续停机补件为父目录 `post-unknown-independent-stop.json`。

## 最终独立正常链

新父 `backup-schedule-pg-cluster-43c15e8aa66843fe92912386dd07fc71`、子 `backup-schedule-normal-e0aca7f21b154d1a883985cb8778d54f` 通过。原92484→59eab6退出0，父52.844秒、四浏览器10.3秒；原220／300秒预算与业务03:00／30天规则未改。这是有限运行时长，不是SLA或自然跨日证明。

- 当前0045新源为 `laicai_test_process_02eebbdf1c794c72ab65899a45bb3a6c`／OID16384／owner laicai(10)／系统标识 `7700468521139497360`，标记 `laicai-process-smoke-owner:cd9049127e5d4302bd3fd99b4820407f`；源及新template0恢复目标单独核对实际身份，不借配置URL哈希作PG证明。
- 正常CLI初始化、规划、安装后，两次精确自有Task.Run分别产生created与not_due，持原pythonw及venv launcher身份／句柄，四退出均0；9个原CLI／TaskStart子进程退出0。任务GUID与子PID为单一任务、唯一新run目录、排除自然触发后的有限因果关系，不声称TaskScheduler直接提供了Python PID映射。
- 原完整归档6文件／2,303,979字节，first＝second＝current，第二次未新增归档；产品恢复后完整69表／106保护／13序列、目录／自选／审计事实和类型指纹一致。源前后与目标快照SHA相同；此源无非空财务事实，不计非空账户恢复或Worker恢复。
- 正常8054 API直接提供本轮dist及实际状态，四独立浏览器文档各显式读一次；56份浏览器正文＋3份TCP正文共59份、6,258,686字节，无仅响应头条目。30份dist目录核对一致，浏览器实际读取其中10类文档／资产；四份≤64KiB原生summary副本逐字节／SHA等于必须成功的PW原正文，副本不另计HTTP，也不补缺失正文。未替换响应、增加GET或改生产读取器；该有限观测环境不作无观测性能承诺。
- 每宽core／evidence各一图，共8PNG；独立复核另看首unknown的8图。实际clientWidth1440／1024／390／320，新控件至少44px，展开文字／日期／ID无横溢或裁切。fullPage不表示同屏，320不冒称经典滚动条机型；周围报价明确DEMO，不当真实行情证据。
- API原server／launcher双退出0、浏览器原退出0与后代确认，任务正常移除且不存在。原目标与源名称／OID都不存在，系统库目录保持，PG smart stop及原PG退出0；最终临时密码删除，数据目录及归档证据保留。没有启动研究Worker或切换日常服务。

1904项源码／配置／锁／7PS初始＝最终＝当前，源封存SHA `10bda0dd3e3c23e75b44d8304b21f6c5fec0cdd759e333a665518fcbbb7ef2a9`。父receipt SHA `12525b90836d4a735ccdf6715236d83435ea55107dfff9f0dee598d360912db4`，子SHA `d778b57885c04901671b3ec64b0d17e71b5bad250ff25b07ca229ffd39da25ee`。

新父 `independent-audit.json` SHA `e3d9f61ba5411294ffd69d1c99eba9426f99e02226dd28b333f2cbdc248b5567`；`independent-visual.json` SHA `2a21a80eb48d7ad291d5c07997dd58444248ee38c6aca3d93b39534508a380d2`。独立文件重开0不代替原根退出；旧unknown及后续停机SHA分别保持。

## 后续

默认仍未配置日常计划，不把本次手动Task.Run算作自然03:00或多日稳定。实际日常计划激活、凭据轮换、镜像／密钥保管、完整金融恢复及T18／T19／T20继续分别推进。
