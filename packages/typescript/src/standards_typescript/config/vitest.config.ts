import type { ConfigEnv } from "vitest/config";
import { defineConfig } from "vitest/config";

const modes = {
  explore: { bail: 0, runs: 100_000 },
  fast: { bail: 0, runs: 10, seed: 42 },
  full: { bail: 0, runs: 1000, seed: 42 },
  mutation: { bail: 1, runs: 10, seed: 42 },
} as const;

type Mode = keyof typeof modes;

const isMode = (mode: string): mode is Mode => Object.hasOwn(modes, mode);

export default defineConfig(({ mode }: Readonly<ConfigEnv>) => {
  const chosen: Mode = isMode(mode) ? mode : "mutation";
  const { bail, ...arbitrary } = modes[chosen];
  const full = chosen === "full";
  return {
    test: {
      bail,
      coverage: { enabled: full, provider: "v8" as const, reporter: ["text"] },
      provide: { arbitrary },
      setupFiles: [new URL("vitest.setup.ts", import.meta.url).href],
      tags: [{ description: "runs only in the full mode", name: "slow" }],
      tagsFilter: full || chosen === "explore" ? [] : ["!slow"],
    },
  };
});
