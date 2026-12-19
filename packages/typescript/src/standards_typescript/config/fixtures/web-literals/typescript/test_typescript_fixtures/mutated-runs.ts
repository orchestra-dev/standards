import { Arbitrary, Effect, Schema } from "effect";
import { expect, it } from "@effect/vitest";
import { greet } from "./index.ts";
import { readConfigureGlobal } from "fast-check";

const runs = Effect.map(
  Arbitrary.checkEffect(Arbitrary.schema(Schema.String), (name) => greet({ name }).endsWith(name)),
  (result) => (result._tag === "Passed" ? result.runs : 0),
);

it.effect("checks the cases of a mode of the standard", () =>
  Effect.map(runs, (count) => {
    expect([10, 1000]).toContain(count);
  }),
);

it("uses the shared fast-check mutation profile", () => {
  expect(readConfigureGlobal()).toStrictEqual({ numRuns: 10, seed: 42 });
});
