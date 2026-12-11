// Capture documentation screenshots:  node e2e/screenshots.mjs [baseURL] [outDir]
import { chromium } from "@playwright/test";
const base = process.argv[2] ?? "http://127.0.0.1:8080";
const out = process.argv[3] ?? "../docs/screenshots";
const PAGES = [
  ["/", "01-overview"], ["/map", "02-tower-map"], ["/cell", "03-cell-info"], ["/signal", "04-signal-analytics"],
  ["/spectrum", "05-frequency-monitor"], ["/rf", "06-rf-simulator"], ["/polarization", "07-polarization"],
  ["/crypto", "08-encryption-center"], ["/security", "09-security-monitor"], ["/anomaly", "10-anomaly-detection"],
  ["/lab", "11-attack-defense-lab"], ["/forensics", "12-forensics"], ["/alerts", "13-alert-center"],
  ["/reports", "14-reports"], ["/admin", "15-admin"], ["/localization", "16-source-localization"],
  ["/live", "17-live-monitor"], ["/activity", "18-user-activity"],
];
const browser = await chromium.launch(process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {});
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
await page.goto(base);
await page.getByLabel("Username").fill("admin");
await page.getByLabel("Password").fill(process.env.CELLGUARD_ADMIN_PASSWORD ?? "CellGuard!Admin2026");
await page.getByRole("button", { name: /sign in/i }).click();
await page.getByText(/sign out/i).waitFor();
for (const [path, name] of PAGES) {
  await page.goto(base + path);
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(800);
  if (path === "/localization") {
    await page.getByRole("button", { name: /trace source/i }).click();
    await page.getByText(/localized|ambiguous|not localizable/i).first().waitFor({ timeout: 60000 });
    await page.waitForTimeout(1500);
  }
  await page.screenshot({ path: `${out}/${name}.png`, fullPage: path === "/localization" });
  console.log("saved", name);
}
await browser.close();
