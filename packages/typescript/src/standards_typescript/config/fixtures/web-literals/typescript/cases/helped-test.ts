import { describe, expect, it } from "@effect/vitest";

const words = (): ReadonlyArray<string> => "a b".split(" ");

describe("counted", () => {
	it("counts words", () => {
		expect.hasAssertions();
		expect(words()).toHaveLength(2);
	});
});
