import { configureGlobal } from "fast-check";
import { inject } from "vitest";

declare module "vitest" {
  interface ProvidedContext {
    readonly fastCheckRuns: number;
  }
}

configureGlobal({ numRuns: inject("fastCheckRuns"), seed: 42 });
