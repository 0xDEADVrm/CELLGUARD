import { defineConfig } from "@playwright/test";

// Run against the Laravel gateway serving the built SPA (:8080), or vite dev (:5173).
export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  use: {
    baseURL: process.env.CELLGUARD_URL ?? "http://127.0.0.1:8080",
    launchOptions: process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {},
    trace: "off",
  },
});
