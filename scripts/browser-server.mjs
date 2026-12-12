/** Launch Python without shell interpolation, including executable paths with spaces. */
import { spawn } from "node:child_process";

const python =
  process.env.FAMILYSUBS_PYTHON ||
  (process.platform === "win32"
    ? ".venv\\Scripts\\python.exe"
    : ".venv/bin/python");
const child = spawn(python, ["tests/browser/server.py"], { stdio: "inherit" });
for (const signal of ["SIGINT", "SIGTERM"])
  process.on(signal, () => child.kill(signal));
child.on("error", (error) => {
  console.error(`Could not start the browser fixture: ${error.message}`);
  process.exitCode = 1;
});
child.on("exit", (code) => process.exit(code ?? 1));
