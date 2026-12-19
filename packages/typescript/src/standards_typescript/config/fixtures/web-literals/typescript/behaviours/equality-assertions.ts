import { describe, expect, it } from "@effect/vitest";
import { doubled } from "./doubled.ts";

describe(doubled, () => {
  it("doubles two", () => {
    expect.hasAssertions();
    expect(doubled(2)).toBe(4);
  });

  it("changes two", () => {
    expect.hasAssertions();
    expect(doubled(2)).not.toBe(2);
  });
});
