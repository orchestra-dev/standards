import shared from "#standards/oxlint";

export default {
  extends: [shared],
  overrides: [
    { files: ["packages/ui/src/extra.ts"], rules: {
      "no-restricted-globals": ["error", { message: "Old project ban.", name: "console" }],
    } },
    { files: ["packages/ui/src/extra.ts"], rules: {
      "no-restricted-globals": ["error", { message: "Current project ban.", name: "console" }],
      "no-restricted-properties": ["error", {
        message: "Project property ban.", object: "globalThis", property: "console",
      }],
    } },
  ],
};
