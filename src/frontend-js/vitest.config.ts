import { realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// On Windows a shell may start in "f:\..." while Node knows the folder as "F:\...". Node then loads
// vitest twice (one copy per spelling) and `describe` fails with "reading 'config'". The canonical
// path from the file system has one spelling.
const here = (path: string) => realpathSync.native(fileURLToPath(new URL(path, import.meta.url)));

export default defineConfig({
  root: here("."),
  resolve: {
    alias: [
      // Only "@/..." (our src folder), never a scoped package such as "@vitest/...".
      { find: /^@\//, replacement: `${here("./src")}/` },
      // `server-only` throws outside Next's server build; tests run in plain Node.
      { find: /^server-only$/, replacement: here("./tests/stubs/server-only.ts") },
    ],
  },
  test: {
    environment: "node", // component tests switch to jsdom with a `@vitest-environment jsdom` comment
    include: ["tests/**/*.test.{ts,tsx}"],
    setupFiles: ["./tests/setup.ts"],
  },
});
