/** Regenerate the README images through the same real browser journey as CI. */
import { spawnSync } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

// A short, real temporary path keeps the published folder examples readable.
const root = mkdtempSync(
  join(process.platform === "darwin" ? "/tmp" : tmpdir(), "familysubs-demo-"),
);
const result = spawnSync(
  process.execPath,
  ["node_modules/@playwright/test/cli.js", "test", ...process.argv.slice(2)],
  {
    stdio: "inherit",
    env: {
      ...process.env,
      FAMILYSUBS_TEST_ROOT: root,
      UPDATE_SCREENSHOTS: "1",
    },
  },
);
process.exit(result.status ?? 1);
