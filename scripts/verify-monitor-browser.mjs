import { chromium } from "../frontend/node_modules/@playwright/test/index.mjs";
import { mkdir, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import path from "node:path";

const args = process.argv.slice(2);
const base = args[args.indexOf("--url") + 1];
const output = args[args.indexOf("--output") + 1];
if (
  !/^http:\/\/127\.0\.0\.1:\d+$/.test(base ?? "") ||
  !path.isAbsolute(output ?? "")
)
  throw new Error("MONITOR_BROWSER_ARGUMENTS_INVALID");
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ headless: true });
const proof = {
  contract: "monitor-browser-test/v1",
  syntheticTestSource: true,
  widths: [],
};
try {
  for (const width of [1440, 1024, 390, 320]) {
    const context = await browser.newContext({
      viewport: { width, height: 1000 },
      locale: "zh-CN",
      reducedMotion: "reduce",
    });
    const page = await context.newPage();
    const errors = [];
    const bodies = [];
    const resources = [];
    const pending = [];
    page.on("pageerror", (error) => errors.push(error.name));
    page.on("response", (response) => {
      const url = new URL(response.url());
      if (url.origin !== base) return;
      pending.push(
        (async () => {
          const body = await response.body();
          const resource = {
            path: url.pathname,
            type: response.request().resourceType(),
            status: response.status(),
            headers: await response.headersArray(),
            bytes: body.length,
            sha256: createHash("sha256").update(body).digest("hex"),
          };
          resources.push(resource);
          await writeFile(
            path.join(output, `resource-${width}-${resources.length}.body`),
            body,
          );
          if (url.pathname !== "/api/v1/monitor") return;
          bodies.push({
            status: response.status(),
            bytes: body.length,
            sha256: createHash("sha256").update(body).digest("hex"),
          });
          await writeFile(
            path.join(output, `browser-${width}-${bodies.length}.json`),
            body,
          );
        })(),
      );
    });
    await page.goto(base, { waitUntil: "networkidle" });
    await page
      .getByRole("status")
      .filter({ hasText: "分钟行情已核对" })
      .waitFor();
    await page.getByText("隔离测试标的", { exact: true }).first().waitFor();
    await page.getByRole("heading", { name: "价格提醒" }).waitFor();
    const nav = page.getByRole("navigation", { name: "主导航" });
    if (
      await nav.getByRole("button", { name: "策略", exact: true }).isVisible()
    )
      throw new Error("ADVANCED_TOOLS_NOT_COLLAPSED");
    await nav.getByText("高级工具", { exact: true }).click();
    await nav
      .getByRole("button", { name: "策略", exact: true })
      .waitFor({ state: "visible" });
    await nav.getByText("高级工具", { exact: true }).click();
    const noOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth + 1,
    );
    if (!noOverflow) throw new Error("MONITOR_HORIZONTAL_OVERFLOW");
    await page.screenshot({
      path: path.join(output, `monitor-${width}.png`),
      fullPage: true,
    });
    await page.getByLabel("预览设置").click();
    await page.getByLabel("数据模式").selectOption("demo");
    await page.locator('[data-monitor-mode="demo"]').waitFor();
    await page.getByText("合成数据预览", { exact: true }).waitFor();
    const sourceText = await page.locator(".monitor-workspace").innerText();
    if (sourceText.includes("隔离测试标的"))
      throw new Error("MONITOR_MODE_DATA_LEAK");
    await Promise.all(pending);
    if (
      errors.length ||
      bodies.length === 0 ||
      bodies.some((body) => body.status !== 200) ||
      resources.some(
        (item) =>
          ["document", "script", "stylesheet"].includes(item.type) &&
          item.status !== 200,
      )
    )
      throw new Error("MONITOR_BROWSER_EVIDENCE_UNCONFIRMED");
    proof.widths.push({
      width,
      noOverflow,
      pageErrors: errors,
      responses: bodies,
      resources,
    });
    await context.close();
  }
  await writeFile(
    path.join(output, "browser-proof.json"),
    JSON.stringify(proof, null, 2),
  );
  process.stdout.write(
    JSON.stringify({
      passed: true,
      widths: proof.widths.map((item) => item.width),
    }),
  );
} finally {
  await browser.close();
}
