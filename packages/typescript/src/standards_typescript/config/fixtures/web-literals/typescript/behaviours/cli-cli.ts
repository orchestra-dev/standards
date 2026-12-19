import { Effect } from "effect";
import { shout } from "./extra.ts";

Effect.runSync(Effect.sync(() => shout("Ada")));
