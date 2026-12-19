import shared from "#standards/oxlint";

export default {
  extends: [shared],
  jsPlugins: ["./missing-plugin.mjs"],
  rules: { "no-bitwise": "warn" },
};
