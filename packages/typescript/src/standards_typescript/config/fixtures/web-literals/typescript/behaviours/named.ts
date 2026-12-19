import { describe, expect, it } from "@effect/vitest";
import { named } from "../test/named.ts";

describe("named", () => {
  it("names Ada", () => {
    expect.hasAssertions();
    expect(named).toBe("Ada");
  });
});
