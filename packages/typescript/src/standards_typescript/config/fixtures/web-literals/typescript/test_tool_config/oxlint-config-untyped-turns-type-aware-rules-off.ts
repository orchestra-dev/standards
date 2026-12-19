import config from "file:///std/oxlint.config.ts";
import standard from "file:///std/oxlint.config.ts";

export default {
	...config,
	options: { ...standard.options, ...config.options, typeAware: false, reportUnusedDisableDirectives: "error" },
	overrides: [
		...(config.overrides ?? []),
	],
};
