import { Arbitrary, Effect, Schema } from "effect";
import { expect, it } from "@effect/vitest";

const runs = Effect.map(
  Arbitrary.checkEffect(Arbitrary.schema(Schema.Number), () => true),
  (result) => (result._tag === "Passed" ? result.runs : 0),
);

it.effect("checks {fast} cases", () =>
  Effect.map(runs, (count) => {
    expect(count).toBe({fast});
  }),
);

it.effect(
  "checks {slow} cases when slow",
  () =>
    Effect.map(runs, (count) => {
      expect(count).toBe({slow});
    }),
  { tags: ["slow"] },
);
