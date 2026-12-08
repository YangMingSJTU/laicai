/** Bounded stdin-only production DTO admission. Never starts a browser or fetches data. */
import assert from "node:assert/strict";
import process from "node:process";
import { fileURLToPath } from "node:url";
import path from "node:path";
import {
  admitPublicMonitor,
  MAX_PUBLIC_MONITOR_BYTES,
} from "./public_monitor_contract.mjs";

export async function main(
  args = process.argv.slice(2),
  input = process.stdin,
  output = process.stdout,
) {
  if (args.length === 0 || (args.length === 1 && args[0] === "--help")) {
    output.write(
      "node scripts/validate_public_monitor_snapshot.mjs --stdin [--require-v2|--require-v3]\n",
    );
    return 0;
  }
  assert.ok(
    JSON.stringify(args) === '["--stdin"]' ||
      JSON.stringify(args) === '["--stdin","--require-v2"]' ||
      JSON.stringify(args) === '["--stdin","--require-v3"]',
  );
  const chunks = [];
  let bytes = 0;
  for await (const chunk of input) {
    const raw = Buffer.from(chunk);
    bytes += raw.length;
    assert.ok(bytes <= MAX_PUBLIC_MONITOR_BYTES);
    chunks.push(raw);
  }
  const { receipt } = await admitPublicMonitor(Buffer.concat(chunks), {
    requireV2: args.includes("--require-v2"),
    requireV3: args.includes("--require-v3"),
  });
  output.write(JSON.stringify(receipt) + "\n");
  return 0;
}

if (
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  try {
    process.exitCode = await main();
  } catch {
    process.stderr.write("PUBLIC_MONITOR_PAYLOAD_REJECTED\n");
    process.exitCode = 2;
  }
}
