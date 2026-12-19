import { describe, expect, it } from "@effect/vitest";
import { check as evaluate, integer, property, readConfigureGlobal, sample } from "fast-check";

const read = (Math: { readonly random: () => number }): number => Math.random();

describe("deterministic tests", () => {
  it("uses fixed test inputs", () => {
    expect.hasAssertions();
    const clock = { now: (): number => 20 };
    const uuid = "10000000-0000-4000-8000-000000000000";
    expect(read({ random: clock.now })).toBe(20);
    expect(uuid).toHaveLength(36);
  });

  it("uses the shared fast-check profile", () => {
    expect.hasAssertions();
    expect(readConfigureGlobal()).toStrictEqual({ numRuns: 1000, seed: 42 });
    const draws = sample(integer());
    expect(draws).toHaveLength(1000);
    expect(draws.slice(0, 3)).toStrictEqual([9, -994_490_854, -1_536_816_376]);
    const statement = property(integer(), Number.isInteger);
    expect(evaluate(statement, { examples: [[17]] }).failed).toBe(false);
  });
});
