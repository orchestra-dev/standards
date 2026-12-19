import config from "file:///p/oxlint.config.ts";
import standard from "file:///run/std/oxlint.config.ts";
import { inspectConfig } from "file:///run/std/oxlint-inspection.config.mjs";

inspectConfig("/logs/inspection.json", config, standard);
export default config;
