import { spawnSync } from "node:child_process";
import path from "node:path";

/** Create the fixed test users (and reset any earlier run) before the browser starts. */
export default function globalSetup() {
  const root = path.resolve(import.meta.dirname, "../../..");
  const result = spawnSync("uv", ["run", "python", "-m", "scripts.e2e_seed"], {
    cwd: root,
    encoding: "utf-8",
    shell: process.platform === "win32",
  });
  if (result.status !== 0) {
    throw new Error(`Could not create the test users:\n${result.stdout}\n${result.stderr}`);
  }
}
