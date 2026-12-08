# 网页直连本机 Ollama 验证（2026-12-08）

**有条件可行，已做真实本机推理。** 当前11434主实例已经安装模型，但拒绝来财Pages的Origin；初次实际浏览器连接被CORS阻断。随后按单独授权启动仅监听127.0.0.1:11435的临时实例，在隔离浏览器context内显式授予本地网络权限，实际Pages完成tags／show／chat，模型真实回复“连接成功”。该临时实例现已正常退出，原11434未更改或重启。

这不是已上线的AI功能、默认访客权限或投资分析验收。两轮原件分开保留，后一次成功没有重标前一次阻断。

## 1. 本机事实与第一次实际阻断

只读检查范围限Ollama命令／同名进程、11434监听和其API。未枚举无关进程或打印全局环境配置。

| 项目 | 实际结果 |
| --- | --- |
| 安装／运行 | 已安装并运行Ollama，API版本`0.40.21`；11434仅监听`127.0.0.1`，owner确为Ollama |
| 已下载模型 | `llama3:latest`，8.0B、Q4_0，模型列表原size为4661224676字节；没有下载新模型 |
| 无Origin的原生GET version／tags | 均200，模型列表实际非空 |
| 带Pages Origin的原生GET tags | 403，实收空正文及响应头已保存 |
| 带相同Origin的chat JSON预检OPTIONS | 403；没有提交chat正文 |
| 实际Pages浏览器GET tags | JS `TypeError: Failed to fetch`；Chromium CDP精确错误为`MissingAllowOriginHeader`，没有拿到可读正文 |

第一轮Origin是`https://yangmingsjtu.github.io`，不含`/laicai/`路径。实际打开的页面为[当前来财Pages](https://yangmingsjtu.github.io/laicai/)，HTTPS document实收200，并保存原HTML／headers／body SHA。页面内只临时插入明确标注的探测按钮，不修改部署资产。

原件：[第一次proof](../artifacts/ollama-connectivity-20261208-18bb1580/proof.json)，原工具chunk`afdff2`实际exit0，表示探测完整结束，**不是连接成功**。原`status=browser_connection_blocked`、截图、实际脚本副本和4份原生响应正文保持。浏览器正常close且已断开。

本轮新context中`loopback-network`／`local-network`／兼容名`local-network-access`均为`prompt`，未授予。当前正常浏览器代理使CDP将页面initiator地址空间标为Loopback；因此能够证明CORS阻断，不能据此声称真正public地址空间下的LNA权限检查已通过或已失败。CORS与浏览器本地网络权限是两层独立条件。

## 2. 获准的临时实例与真实调用

启动前重新确认11435空闲。专用hidden-console controller创建独立Ollama进程组，子进程仅配置以下三项Ollama环境变量，没有改用户／系统环境或原11434：

```text
OLLAMA_HOST=127.0.0.1:11435
OLLAMA_ORIGINS=https://yangmingsjtu.github.io
OLLAMA_NO_CLOUD=1
```

复用原本地模型manifest／权重，不拉取新模型。临时实例日志实际确认`Ollama cloud disabled: true`；只读监听PID、原生创建时钟和image与本次ready原件精确匹配后才测试。没有0.0.0.0或外网监听，也没有通配Origin设置。

新隔离context仅对Pages origin调用受支持的`grantPermissions(['local-network-access'])`，查询后权限为granted。未设置关闭浏览器安全的参数，未改变用户浏览器profile。实际按钮依次发送：

| 真实请求 | 结果 | 实际浏览器可读正文 |
| --- | --- | --- |
| GET `/api/tags` | 200，原模型仍在 | 433字节，SHA`8acccf6b0a105dadb62f7f9c3e8e868aa35421f417e93ee96b4adb41f807d8dc` |
| POST `/api/show`，只指定原model | 200，本地GGUF元数据 | 39963字节，SHA`8566ca9ee856285d8bcd3d36551dc42ca34e9353737d06cb1ee99c6bdfae8258` |
| POST `/api/chat`，固定合成短提示 | 200，`done=true`、`done_reason=stop`，原回复“连接成功” | 342字节，SHA`18cca53d46146a2b3905a1129f2ad358dc512e3784fe9888a877ea8eb4f5df25` |

三份正文均由页面JS实际消费arrayBuffer保存，再与Playwright独立response.body逐字节SHA核对。它们不是Native请求正文的替代、route fixture或模拟结果。实际API peer为127.0.0.1:11435，ACAO精确为Pages origin，无Cookie／Authorization。

chat只含公开合成连接文本，不含真实股票／账号／行情资料或交易建议；`stream=false`、`num_predict=32`、temperature为0、`keep_alive=0`。实际生成3个token。原响应登记总耗时约53.89秒，其中模型载入约39.56秒；这是一次冷启动观测，不是性能SLA，不能向用户承诺固定响应速度。未来界面需要解释模型加载、显示等待并允许取消。

原件：[授权后实际proof](../artifacts/ollama-authorized-chat-20261208-7a6e5381/proof.json)及同目录原HTML、三份JS正文、三份独立浏览器正文、两份原生元数据／预检正文与截图。测试脚本原副本已封存，后续帮助文案修订不改写该次原script SHA。

## 3. `/api/show`对本地模型校验的意义

本次真实响应具有`details`、`model_info`、`capabilities`、`modified_at`等字段。`details.format=gguf`、family为`llama`、parameter_size为`8.0B`、quantization_level为`Q4_0`；顶层没有`remote_model`或`remote_host`字段。

`capabilities`实际只有`completion`，但实际`/api/chat`调用成功；客户端不能因此硬要求该列表包含`chat`而误拒绝。应验证选择的本地模型、GGUF与远程标记，再处理实际API结果，不把模型名称或单一字段当作收益／分析正确性证明。

原show还含modelfile／template／license等正文。它们仅随本地原始证据保存，本文与产品界面不展示内部modelfile路径；连接UI只需必要的模型名称与格式信息。

## 4. 正常停止与原件复核

原工具session65558、chunk`da988c`实际退出0。私有编排原件位于`.local/ollama-browser-temporary-20261208/7a6e5381/`：

- Node的Popen与持有的原Native都退出0；实际浏览器close完成并断开。
- controller向自己创建、原Native绑定的Ollama进程组发送CTRL_BREAK，原Ollama Popen／Native均实际退出0；11435端口释放，句柄关闭。未使用TerminateProcess、Kill或Stop-Process，不把信号发给原11434。
- controller原Popen／Native也实际退出0。原11434的PID、100ns出生时钟、image、活动状态和监听owner前后一致；它没有被重启。
- `launch-result.json`、`controller-result.json`和原stdout／stderr各有SHA；不是凭pipe EOF猜退出。该有限证据不等于第三方程序所有内部资源或所有将来异常分支的生命周期证明。

两轮保存的实际正文、脚本副本、stdio及退出记录已离线重开核对，结果为`.local/ollama-browser-temporary-20261208/7a6e5381/offline-originals-audit.json`。原工具终态明确标为转录，另有原持有Native／Popen票据，不混作新的进程观察。

## 5. 接入边界与官方依据

公开网页的`127.0.0.1`指向**访客自己的电脑**，不是维护者电脑。共享行情可继续来自现有只读API；每位想使用本地AI的访客仍须自己运行Ollama、有合适本地模型、允许精确网页Origin，并按其浏览器要求允许访问本机服务。手机上的localhost也不会自动连到这台Windows电脑。

当前11434仍保原CORS行为；11435只是这次已停止的专用测试实例。产品应该通过显式“连接本机模型／开始分析”按钮触发，连接失败不影响盯盘；不自动下载模型、重启服务、允许所有Origin或将本机模型暴露至公网。保存的当前推荐依据与模型生成解释必须分开，本文没有验证证券分析质量。

官方[Ollama本机FAQ](https://docs.ollama.com/faq)说明默认loopback监听、额外Origin配置及Windows环境变量在应用启动时继承；[模型列表API](https://docs.ollama.com/api/tags)用于实际列模型。Chrome当前[Local Network Access说明](https://developer.chrome.com/docs/modern-web-guidance/guides/security/local-network-access)区分loopback与本地网络权限，并要求跨源读取仍满足标准CORS。此次授权context与当前代理地址分类不能扩大为所有浏览器／网络路径的LNA默认许可。

正常停止方案依据Microsoft的[控制台进程组](https://learn.microsoft.com/en-us/windows/console/console-process-groups)／[GenerateConsoleCtrlEvent](https://learn.microsoft.com/en-us/windows/console/generateconsolectrlevent)，以及Go的[Windows信号行为](https://pkg.go.dev/os/signal#hdr-Windows)。本轮还用原持有句柄和实际退出验证了该具体实例，不只依赖文档推断。

复用入口为[`probe_local_ollama_browser.mjs`](../scripts/probe_local_ollama_browser.mjs)，默认inert，`--self-test`不联网。普通`--run --output <全新artifacts目录>`只测11434元数据与真实页面；临时实例模式另外要求本次真实owner生成的ready原件，已停止的旧ready不能复用为活动实例。该脚本不负责安装、长期托管或控制用户的Ollama服务。
