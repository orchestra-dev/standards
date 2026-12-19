import { Effect, Option } from "effect";
import { Greeting, greet } from "@fixture/core";
import { KeyValueStore } from "effect/persistence";
import { runtime } from "./runtime.ts";

const greeting = runtime.atom(
  Effect.gen(function* readGreeting() {
    const store = yield* KeyValueStore.KeyValueStore;
    const stored = yield* KeyValueStore.toSchemaStore(store, Greeting).get("greeting");
    return greet(Option.getOrElse(stored, () => ({ name: "UI" })));
  }),
);

export { greeting };
