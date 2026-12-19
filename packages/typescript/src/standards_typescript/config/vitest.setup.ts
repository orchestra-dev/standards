import { configureGlobal } from "effect/Arbitrary";
import { inject } from "vitest";

declare module "vitest" {
  interface ProvidedContext {
    readonly arbitrary: { readonly runs: number; readonly seed?: number };
  }
}

configureGlobal({ check: inject("arbitrary") });
