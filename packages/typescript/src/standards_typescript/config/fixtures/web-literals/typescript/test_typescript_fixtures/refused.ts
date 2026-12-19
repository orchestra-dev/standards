import { randomUUID as randomId } from "node:crypto";
import { describe, expect, it } from "@effect/vitest";
import fc, { assert as verify, configureGlobal as setProfile } from "fast-check";

describe("nondeterministic inputs", () => {
  it("draws directly from the runtime", () => {
    expect.hasAssertions();
    expect(Math.random()).toBeLessThan(1);
    expect(Date.now()).toBeGreaterThan(0);
    expect(randomId()).toBeTruthy();
  });

  it("overrides the property profile", () => {
    expect.hasAssertions();
    const statement = fc.property(fc.integer(), Number.isInteger);
    const defaults = { seed: 12 };
    verify(statement, { ...defaults });
    expect(fc.check(statement, { numRuns: 20 }).failed).toBe(false);
    setProfile({ verbose: true });
    fc.resetConfigureGlobal();
  });
});
