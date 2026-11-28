import { spawn } from "node:child_process";
import { existsSync } from "node:fs";

const python = existsSync(".venv/Scripts/python.exe")
  ? ".venv/Scripts/python.exe"
  : process.platform === "win32"
    ? "python"
    : "python3";

const child = spawn(python, ["-m", "web.server"], {
  stdio: "inherit",
  env: {
    ...process.env,
    NEXUS_NO_BROWSER: "1",
    NEXUS_PORT: process.env.NEXUS_PORT || "4000",
  },
});

child.on("exit", (code) => process.exit(code ?? 0));
