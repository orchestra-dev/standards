import { Greeting, GreetingJson, greet } from "./index.ts";
import { assert, property, string } from "fast-check";
import { describe, expect, it } from "@effect/vitest";
import { Schema } from "effect";

const greetings = string().map((name) => Greeting.make({ name }));
const toJson = Schema.encodeUnknownSync(GreetingJson);
const fromJson = Schema.decodeUnknownSync(GreetingJson);

describe(greet, () => {
  it("greets by name", () => {
    expect.hasAssertions();
    expect(greet({ name: "Ada" })).toBe("Hello, Ada");
  });

  it.prop(
    "greets every name",
    { name: Schema.String },
    ({ name }) => greet({ name }) === `Hello, ${name}`,
  );
});

describe("the greeting contract", () => {
  it("round-trips a greeting through its JSON contract", () => {
    expect.hasAssertions();
    assert(
      property(greetings, (greeting) => {
        expect(fromJson(toJson(greeting))).toStrictEqual(greeting);
      }),
      { examples: [[Greeting.make({ name: String.fromCodePoint(0) })]] },
    );
  });

  it("is a name", () => {
    expect.hasAssertions();
    expect(Object.keys(Greeting.fields)).toStrictEqual(["name"]);
  });
});
