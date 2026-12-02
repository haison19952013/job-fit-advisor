// Starts vitest from the canonical spelling of this folder.
//
// On Windows a terminal may start in "f:\...", while Node knows the same folder as "F:\...". Node then
// loads vitest twice (one copy per spelling) and every `describe` fails with
// "Cannot read properties of undefined (reading 'config')". Starting vitest in a child process whose
// working directory is the canonical path gives one spelling everywhere. Harmless on other systems.
import { spawnSync } from "node:child_process";
import { realpathSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = realpathSync.native(join(dirname(fileURLToPath(import.meta.url)), ".."));
const vitest = join(root, "node_modules", "vitest", "vitest.mjs");

const result = spawnSync(process.execPath, [vitest, "run", ...process.argv.slice(2)], {
  cwd: root,
  stdio: "inherit",
});
process.exit(result.status ?? 1);
