import { beforeEach, describe, expect, it } from "@effect/vitest";

describe("counted", () => {
	beforeEach(() => {
		expect.hasAssertions();
	});

	it("counts words", () => {
		expect("a b".split(" ")).toHaveLength(2);
	});
});
