import { createInterface } from 'node:readline';
import { createConnector, PAGES_ORIGIN } from './server.mjs';
import { createCodexRuntime, VERSION } from './runtime.mjs';

const usage = `Laicai 本机 AI 连接器 ${VERSION}
用法：npm --prefix ai-connector start -- [--check] [--codex-path <原生可执行文件绝对路径>] [--allow-origin <本地开发来源>]
只监听 http://127.0.0.1:11436；默认允许 https://yangmingsjtu.github.io。
--check 只输出检测状态，不登录、不调用模型。
开发来源只接受显式 http://localhost:端口 或 http://127.0.0.1:端口。
运行后输入 new-code 生成新的一次性配对码，输入 stop 或按 Ctrl+C 退出。`;

async function main(args) {
  if (args.includes('--help')) { console.log(usage); return; }
  const options = {}, origins = [PAGES_ORIGIN]; let check = false;
  for (let i = 0; i < args.length; i += 1) {
    const arg = args[i];
    if (arg === '--check') check = true;
    else if (arg === '--codex-path' && args[i + 1]) options.executable = args[++i];
    else if (arg === '--allow-origin' && args[i + 1]) origins.push(args[++i]);
    else throw new Error('ARGUMENT_INVALID');
  }
  const runtime = createCodexRuntime(options);
  if (check) { console.log(JSON.stringify((await runtime.inspect()).status)); return; }
  const connector = createConnector({ runtime, allowedOrigins: origins });
  await connector.listen();
  console.log(`本机 AI 连接器已启动：http://127.0.0.1:11436\n一次性配对码（10 分钟有效）：${connector.pairingCode}\n只在本机网页填写，不转发。重启后需要重新配对。输入 new-code 换码，stop 退出。`);
  const input = createInterface({ input: process.stdin, terminal: process.stdin.isTTY });
  let stopped = false;
  const stop = async () => {
    if (stopped) return; stopped = true; input.close();
    await connector.close(); console.log('本机 AI 连接器已停止。');
  };
  input.on('line', (line) => {
    if (line.trim() === 'new-code') console.log(`一次性配对码（10 分钟有效）：${connector.newPairingCode()}`);
    else if (line.trim() === 'stop') void stop();
  });
  process.once('SIGINT', () => void stop()); process.once('SIGTERM', () => void stop());
  input.once('close', () => { if (!stopped) void stop(); });
}

main(process.argv.slice(2)).catch(() => {
  // Do not print arbitrary OS/config/provider exception strings.
  console.error('连接器未能启动。检查 Node 版本、启动参数，以及 11436 端口是否已占用。运行 --help 查看说明。');
  process.exitCode = 1;
});
