import { configureGlobal } from "fast-check";
import { inject } from "vitest";

declare module "vitest" {
  interface ProvidedContext {
    readonly fastCheck: { readonly numRuns: number; readonly seed?: number };
  }
}

configureGlobal(inject("fastCheck"));
