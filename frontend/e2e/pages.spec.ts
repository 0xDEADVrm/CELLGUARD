import { test, expect } from "@playwright/test";

const PAGES = [
  ["/", "Overview"], ["/map", "Tower"], ["/cell", "Cell"], ["/signal", "Signal"],
  ["/spectrum", "Frequency"], ["/rf", "RF"], ["/polarization", "Polarization"],
  ["/crypto", "Encryption"], ["/security", "Security"], ["/anomaly", "Anomaly"], ["/localization", "Source Localization"],
  ["/lab", "Lab"], ["/forensics", "Forensics"], ["/alerts", "Alert"],
  ["/reports", "Reports"], ["/admin", "Settings"], ["/live", "Live Monitor"], ["/activity", "User Activity"],
  ["/field", "Field Validation"], ["/baselines", "Network Baselines"],
];

test("login and visit every dashboard section without errors", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await page.goto("/");
  await page.getByLabel("Username").fill("admin");
  await page.getByLabel("Password").fill(process.env.CELLGUARD_ADMIN_PASSWORD!);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page.getByText(/sign out/i)).toBeVisible();
  for (const [path] of PAGES) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    await expect(page.locator("main")).toBeVisible();
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${path.replace(/\//g, "_") || "root"}.png`, fullPage: true });
  }
  expect(errors.filter((e) => !/tile|openstreetmap|ERR_/i.test(e))).toEqual([]);
});
