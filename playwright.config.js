import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const testRoot =
  process.env.FAMILYSUBS_TEST_ROOT ||
  mkdtempSync(join(tmpdir(), "familysubs-browser-"));
process.env.FAMILYSUBS_TEST_ROOT = testRoot;
export default defineConfig({
  testDir: "./tests/browser",
  fullyParallel: false,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 10_000 },
  retries: 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    browserName: process.env.FAMILYSUBS_BROWSER || "chromium",
    baseURL: "http://127.0.0.1:18787",
    viewport: { width: 1440, height: 1100 },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  webServer: {
    command: "node scripts/browser-server.mjs",
    url: "http://127.0.0.1:18787/api/status",
    reuseExistingServer: false,
    env: {
      FAMILYSUBS_TEST_ROOT: testRoot,
      PYTHONPATH: join(process.cwd(), "src"),
    },
    timeout: 30_000,
  },
});
