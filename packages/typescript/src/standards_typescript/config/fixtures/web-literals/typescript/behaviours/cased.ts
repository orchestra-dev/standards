import { describe, expect, it } from "@effect/vitest";
import { lower } from "./casing.ts";

describe(lower, () => {
  it("lowers a name", () => {
    expect.hasAssertions();
    expect(lower("Ada")).toBe("ada");
  });
});
