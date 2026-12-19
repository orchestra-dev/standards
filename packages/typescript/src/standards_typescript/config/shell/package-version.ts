import { createRequire } from "node:module";
import { join } from "node:path";
import process from "node:process";

const [, , packageName] = process.argv;
if (!packageName) {
  throw new TypeError("Expected the name of an installed package");
}

const local = createRequire(join(process.cwd(), "package.json"));
const manifest: unknown = local(`./node_modules/${packageName}/package.json`);
if (
  typeof manifest !== "object" ||
  manifest === null ||
  !("version" in manifest) ||
  typeof manifest.version !== "string"
) {
  throw new TypeError(`Missing version in ${packageName}/package.json`);
}

process.stdout.write(`${manifest.version}\n`);
