import policy from "#standards/oxlint";
export const config = {
  extends: [policy],
  jsPlugins: ["./local-lint.mjs"],
  overrides: [{
    files: ["packages/core/src/selected.ts", "packages/core/src/ignored.ts"],
    rules: { "local/report": "error" },
  }],
  ignorePatterns: ["packages/core/src/ignored.ts"],
};
