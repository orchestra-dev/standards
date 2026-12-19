import { createRequire } from "node:module";
import path from "node:path";
import process from "node:process";

const installedVersion = (packageName: string): string | undefined => {
  const local = createRequire(path.join(process.cwd(), "package.json"));
  const manifest: unknown = local(`./node_modules/${packageName}/package.json`);
  return typeof manifest === "object" &&
    manifest !== null &&
    "version" in manifest &&
    typeof manifest.version === "string"
    ? manifest.version
    : undefined;
};

const packageArgument = 2;
const packageName = process.argv.at(packageArgument);
const version = packageName && installedVersion(packageName);
if (version) {
  process.stdout.write(`${version}\n`);
} else {
  process.stderr.write(
    packageName
      ? `Missing version in ${packageName}/package.json\n`
      : "Expected the name of an installed package\n",
  );
  process.exitCode = 1;
}
