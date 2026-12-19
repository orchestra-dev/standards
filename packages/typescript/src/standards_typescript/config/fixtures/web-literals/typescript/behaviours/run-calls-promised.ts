import { Effect } from "effect";

export const named = Effect.runPromise(Effect.succeed("Ada"));
