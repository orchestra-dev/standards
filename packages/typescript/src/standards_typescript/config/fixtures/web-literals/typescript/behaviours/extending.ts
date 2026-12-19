import standard from "#standards/oxlint";

const config = {
	extends: [standard],
	rules: {rules},
} as const;

export default config;
