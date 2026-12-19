import config from "file:///std/oxlint.config.ts";
import standard from "file:///std/oxlint.config.ts";

export default {
	...config,
	options: { ...standard.options, ...config.options, reportUnusedDisableDirectives: "error" },
	overrides: [
		...(config.overrides ?? []),
		{ files: ["src/b.ts"], rules: { "eslint/no-bitwise": "off" } },
		{ files: ["**/*.test.ts"], rules: { "typescript/no-floating-promises": "off" } },
	],
};
