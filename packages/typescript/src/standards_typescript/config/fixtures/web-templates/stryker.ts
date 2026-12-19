/*__CONFIG_IMPORT__*//*__PROFILE__*/import schema from "../../@stryker-mutator/core/schema/stryker-schema.json" with { type: "json" };
const configured = config?.mutate;
const mutate = configured === undefined ? schema.properties.mutate.default : configured;
export default (config === null || typeof config === "object") && Array.isArray(mutate)
  ? { ...config, mutate: [...__BASE__, ...__EXCLUDED__]/*__VITEST__*//*__ENFORCED__*//*__REPORTED__*/ }
  : config;
