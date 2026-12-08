/** Public admission reuses the production DTO parser; this module performs no IO except code reads. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile, lstat } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";
import ts from "../frontend/node_modules/typescript/lib/typescript.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const MAX_PUBLIC_MONITOR_BYTES = 1024 * 1024;
const hash = (raw) => createHash("sha256").update(raw).digest("hex");

/** JSON.parse alone silently accepts duplicate keys, including nested ones. */
export function strictPublicJson(input) {
  const raw = typeof input === "string" ? Buffer.from(input, "utf8") : input;
  assert.ok(
    Buffer.isBuffer(raw) &&
      raw.length > 0 &&
      raw.length <= MAX_PUBLIC_MONITOR_BYTES,
  );
  const text = new TextDecoder("utf-8", { fatal: true }).decode(raw);
  const parsed = JSON.parse(text);
  let offset = 0;
  const whitespace = () => {
    while (/[\x20\t\r\n]/.test(text[offset] ?? "!")) offset++;
  };
  const string = () => {
    assert.equal(text[offset], '"');
    const begin = offset++;
    while (offset < text.length) {
      const c = text[offset++];
      if (c === "\\") offset++;
      else if (c === '"') return JSON.parse(text.slice(begin, offset));
    }
    assert.fail("Incomplete string");
  };
  const value = (depth) => {
    assert.ok(depth <= 64);
    whitespace();
    if (text[offset] === '"') string();
    else if (text[offset] === "{") {
      offset++;
      whitespace();
      const keys = new Set();
      if (text[offset] !== "}") {
        while (true) {
          whitespace();
          const key = string();
          assert.ok(!keys.has(key), "Duplicate JSON key");
          keys.add(key);
          whitespace();
          assert.equal(text[offset++], ":");
          value(depth + 1);
          whitespace();
          if (text[offset] !== ",") break;
          offset++;
        }
      }
      assert.equal(text[offset++], "}");
    } else if (text[offset] === "[") {
      offset++;
      whitespace();
      if (text[offset] !== "]") {
        while (true) {
          value(depth + 1);
          whitespace();
          if (text[offset] !== ",") break;
          offset++;
        }
      }
      assert.equal(text[offset++], "]");
    } else {
      const start = offset;
      while (offset < text.length && !/[,\]}\x20\t\r\n]/.test(text[offset]))
        offset++;
      assert.ok(offset > start);
    }
  };
  value(0);
  whitespace();
  assert.equal(offset, text.length);
  return parsed;
}

export async function productionPublicParser() {
  const file = path.join(ROOT, "frontend/src/monitor/monitor-contract.ts");
  const before = await lstat(file);
  assert.ok(
    before.isFile() &&
      !before.isSymbolicLink() &&
      before.nlink === 1 &&
      before.size <= 128 * 1024,
  );
  const raw = await readFile(file);
  const after = await lstat(file);
  assert.equal(before.ino, after.ino);
  assert.equal(before.mtimeMs, after.mtimeMs);
  assert.equal(raw.length, before.size);
  const tree = ts.createSourceFile(
    file,
    raw.toString("utf8"),
    ts.ScriptTarget.ES2022,
    true,
  );
  assert.ok(
    !tree.statements.some(
      (node) =>
        ts.isImportDeclaration(node) ||
        ts.isImportEqualsDeclaration(node) ||
        (ts.isExportDeclaration(node) && node.moduleSpecifier),
    ),
  );
  const compiled = ts.transpileModule(raw.toString("utf8"), {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
    },
    reportDiagnostics: true,
  });
  assert.ok(
    !(compiled.diagnostics ?? []).some(
      (item) => item.category === ts.DiagnosticCategory.Error,
    ),
  );
  const module = await import(
    `data:text/javascript;base64,${Buffer.from(compiled.outputText).toString("base64")}`
  );
  assert.equal(typeof module.parseMonitorSnapshot, "function");
  return {
    parse: module.parseMonitorSnapshot,
    parser_sha256: hash(raw),
    typescript_version: ts.version,
  };
}

function ticks(value) {
  const parts = /^(.*T\d{2}:\d{2}:\d{2})(?:\.(\d{1,7}))?(?:Z|\+00:00)$/.exec(
    value,
  );
  assert.ok(parts);
  return (
    BigInt(Date.parse(parts[1] + "Z")) * 10_000n +
    BigInt((parts[2] ?? "").padEnd(7, "0"))
  );
}
const earliest = (values) =>
  values.reduce(
    (best, value) =>
      best === null || ticks(value) < ticks(best) ? value : best,
    null,
  );

export async function admitPublicMonitor(
  input,
  { requireV2 = false, requireV3 = false, parser } = {},
) {
  const implementation = parser ?? (await productionPublicParser());
  const snapshot = implementation.parse(strictPublicJson(input));
  assert.ok(!(requireV2 && requireV3));
  if (requireV2) assert.equal(snapshot.contract, "intraday-monitor/v2");
  if (requireV3) assert.equal(snapshot.contract, "intraday-monitor/v3");
  for (const family of [
    snapshot.instruments,
    snapshot.rules,
    snapshot.alerts,
  ]) {
    for (const row of family)
      assert.ok(
        !/^(?:TEST|DEMO):/.test(row.instrument_id),
        "Synthetic public identity",
      );
  }
  return {
    snapshot,
    receipt: {
      contract: "public-monitor-admission/v1",
      monitor_contract: snapshot.contract,
      quote_status: snapshot.quote_status,
      availability:
        snapshot.contract === "intraday-monitor/v2" ||
        snapshot.contract === "intraday-monitor/v3"
          ? snapshot.availability
          : null,
      instrument_count: snapshot.instruments.length,
      rule_count: snapshot.rules.length,
      alert_count: snapshot.alerts.length,
      parser_sha256: implementation.parser_sha256,
      typescript_version: implementation.typescript_version,
      earliest_active_until: earliest(
        snapshot.alerts
          .filter((row) => row.active)
          .map((row) => row.valid_until),
      ),
      earliest_snapshot_expires_at: earliest(
        snapshot.instruments
          .filter(
            (row) =>
              row.last_price !== null &&
              (row.availability === "snapshot" || row.availability === "ready"),
          )
          .map((row) => row.snapshot_expires_at ?? row.fresh_until),
      ),
    },
  };
}
