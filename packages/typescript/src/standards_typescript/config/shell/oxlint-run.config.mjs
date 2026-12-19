import { isGenerated, resolution } from "./oxlint-resolution.config.mjs";
import { pathToFileURL } from "node:url";
import process from "node:process";
import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";

const [node, , standard, command, virtual, source, ...args] = process.argv;
const standardUrl = pathToFileURL(standard).href;
const virtualUrl = virtual ? pathToFileURL(virtual).href : "";

const resolvers = Object.freeze({
  generated: (specifier) => ({ format: "module", shortCircuit: true, url: specifier }),
  other: (specifier, context, nextResolve) => nextResolve(specifier, context),
  oxlint: (specifier, context, nextResolve) =>
    nextResolve(specifier, { ...context, parentURL: standardUrl }),
  standard: (_specifier, context, nextResolve) => nextResolve(standardUrl, context),
});

registerHooks({
  load(url, context, nextLoad) {
    return isGenerated(url, virtualUrl)
      ? { format: "module", shortCircuit: true, source: readFileSync(source) }
      : nextLoad(url, context);
  },
  resolve(specifier, context, nextResolve) {
    return resolvers[resolution(specifier, virtualUrl)](specifier, context, nextResolve);
  },
});

process.argv = [node, command, ...args];
await import(pathToFileURL(command).href);
