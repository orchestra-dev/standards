import config from "__CONFIG__";
import { defineConfig, mergeConfig } from "vitest/config";
export default defineConfig(async (env) =>
  mergeConfig(typeof config === "function" ? await config(env) : await config, {
    test: {
      globalSetup: [new URL("__PROJECTS__", import.meta.url).href],
      provide: { fastCheck: env.mode === "explore"
        ? { numRuns: 100000 }
        : { numRuns: env.mode === "full" ? 1000 : 10, seed: 42 } },
      setupFiles: __SETUPS__,
    },
  }),
);
