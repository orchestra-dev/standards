import standard from "#standards/oxlint";
import { defineConfig } from "oxlint";

export default defineConfig({
	extends: [standard],
	rules: { "react/jsx-max-depth": "error" },
});
