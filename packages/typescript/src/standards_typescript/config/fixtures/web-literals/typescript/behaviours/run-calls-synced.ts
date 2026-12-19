import { runSync, succeed } from "effect/Effect";

export const named = runSync(succeed("Ada"));
