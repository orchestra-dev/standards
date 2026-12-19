import standard from "#standards/oxlint";

export default {
	extends: [standard],
	overrides: [
		{
			files: ["**/packages/core/src/per-file.ts"],
			rules: {
				"no-restricted-imports": [
					"warn",
					{ paths: ["./index.ts"] },
				],
			},
		},
	],
	rules: {
		"no-restricted-imports": [
			"error",
			{
				paths: ["./index.ts"],
				patterns: [{ group: ["./private-*"] }],
			},
		],
	},
} as const;
