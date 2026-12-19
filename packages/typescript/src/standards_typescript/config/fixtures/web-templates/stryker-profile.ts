import { resolve } from "node:path";
const configuredVitest = config?.testRunner === "vitest" ? config.vitest?.configFile : undefined;
if (configuredVitest && resolve(__CWD__, configuredVitest) !== resolve(__CWD__, __EXPECTED__)) {
  throw new Error(__MESSAGE__);
}
