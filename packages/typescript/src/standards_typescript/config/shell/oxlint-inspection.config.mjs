import { inspection } from "./oxlint-settings.config.mjs";
import { writeFileSync } from "node:fs";

export const inspectConfig = (path, config, standard) => {
  writeFileSync(path, JSON.stringify(inspection(config, standard)));
};
