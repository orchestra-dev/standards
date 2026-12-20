import cloudflare from "@cloudflare/oxlint-config";
import { defineConfig } from "oxlint";

const ambient = "ambient input and side effects: pass values in from the boundary";
const boundary = "side effect: keep I/O at the boundary";
const nondeterministic = "nondeterministic: pass the value in from the boundary";
const promise = "a Promise: bridge a Promise library with Effect.tryPromise";
const tests = ["**/*.test.{ts,tsx}", "**/test/**"] as const;
const testInputs = [
  "**/*.{test,spec}.{ts,tsx,mts,cts,js,jsx,mjs,cjs}",
  "**/test/**",
  "**/tests/**",
  "**/__tests__/**",
] as const;
const olderEngines = "It forbids syntax for older engines than the standard's target, esnext.";

const strictMatchers =
  "Strict boolean matchers retain the distinction between false and any falsy value.";

const off = {
  "default-case":
    "TypeScript's switch-exhaustiveness-check checks unions and requires a default for open types.",
  "import/no-default-export": "A tool reads its config file's default export.",
  "import/no-named-export": "Contradicts import/no-default-export.",
  "import/prefer-default-export": "Contradicts import/no-default-export.",
  "no-magic-numbers": "A test states the values it expects as literals.",
  "no-ternary": "Contradicts unicorn/prefer-ternary.",
  "no-undefined":
    "With unicorn/no-typeof-undefined and eqeqeq, it leaves no way to test for undefined.",
  "oxc/no-optional-chaining": olderEngines,
  "oxc/no-rest-spread-properties": olderEngines,
  "promise/prefer-await-to-then":
    "It suggests await where oxc/no-async-await forbids it and reports Effect.catch.",
  "react/react-in-jsx-scope":
    "The automatic JSX runtime imports what JSX compiles to, so React needn't be in scope.",
  "require-await":
    "Typescript/require-await, which knows a returned promise, checks async functions in its place.",
  "typescript/consistent-return":
    "The compiler's noImplicitReturns understands exhaustive switches without a default.",
  "typescript/non-nullable-type-assertion-style": "Contradicts typescript/no-non-null-assertion.",
  "typescript/promise-function-async":
    "It requires async where oxc/no-async-await forbids it, including in Effect.tryPromise adapters.",
  "unicorn/no-array-method-this-argument":
    "Effect's data-first combinators, such as Effect.map(self, f), look to it like a callback with a thisArg.",
  "vitest/no-hooks":
    "The setup-from-helpers rule rejects hooks and names the helper to call instead; this rule's help says to inline the setup in each test.",
  "vitest/no-importing-vitest-globals":
    "The standard imports it from @effect/vitest, and vitest's globals are off.",
  "vitest/prefer-to-be-falsy": strictMatchers,
  "vitest/prefer-to-be-truthy": strictMatchers,
  "vitest/require-hook":
    "It moves top-level setup into hooks; a test calls its shared setup as a helper instead.",
  "vitest/require-test-timeout":
    "Vitest's testTimeout bounds every test; a test sets its own only to need another.",
} as const satisfies Record<string, string>;

type Off = keyof typeof off;

const scoped = [
  { files: tests, off: ["no-magic-numbers"] },
  { files: ["**/*.config.{ts,tsx,mts,js,mjs}"], off: ["import/no-default-export"] },
  {
    files: ["**/*.{ts,tsx,mts,cts}"],
    off: ["default-case", "typescript/consistent-return"],
  },
] as const satisfies ReadonlyArray<{
  readonly files: ReadonlyArray<`${string}*${string}`>;
  readonly off: ReadonlyArray<Off>;
}>;

const isScoped = (rule: string): boolean =>
  scoped.some((scope) => scope.off.some((scopedRule) => scopedRule === rule));

const tuned = {
  "max-depth": {
    options: { max: 3 },
    reason: "Match Rust's nesting limit.",
  },
  "max-lines-per-function": {
    options: { IIFEs: true, max: 40, skipBlankLines: true, skipComments: true },
    reason: "Match the 40-line Rust function limit.",
  },
  "max-params": {
    options: { max: 4 },
    reason: "Match Rust's argument limit.",
  },
  "max-statements": {
    options: { max: 20 },
    reason: "Match Python's statement limit.",
  },
  "new-cap": {
    options: { capIsNewExceptionPattern: String.raw`^[A-Z]\w*\.[A-Z]` },
    reason:
      "Effect's constructors are capitalised members of a capitalised module, such as Schema.Struct and Config.String.",
  },
  "no-duplicate-imports": {
    options: { allowSeparateTypeImports: true },
    reason:
      "Cloudflare's import/consistent-type-specifier-style puts type imports in their own declaration.",
  },
  "no-param-reassign": {
    options: { props: true },
    reason: "Parameter mutations include writes to their properties.",
  },
  "no-underscore-dangle": {
    options: { allow: ["_tag"] },
    reason: "Effect's tagged data uses this discriminator as part of its contract.",
  },
  "one-var": {
    options: "never",
    reason:
      'Its default, "always", merges every declaration of a scope into one; each stands alone.',
  },
  "react/function-component-definition": {
    options: { namedComponents: "arrow-function", unnamedComponents: "arrow-function" },
    reason: "Its default, a function declaration, contradicts func-style.",
  },
  "react/jsx-filename-extension": {
    options: { extensions: [".tsx"] },
    reason: "Its default allows JSX only in .jsx files; the standard's JSX is in .tsx files.",
  },
  "typescript/consistent-type-assertions": {
    options: { assertionStyle: "never" },
    reason: "Narrow the value or decode it with a Schema to obtain the type.",
  },
  "typescript/prefer-readonly-parameter-types": {
    options: {
      allow: [
        {
          from: "package",
          name: [
            "API",
            "CallExpression",
            "Checker",
            "ClassDeclaration",
            "ExpressionBase",
            "ExpressionWithTypeArguments",
            "HeritageClause",
            "Identifier",
            "ImportDeclaration",
            "Node",
            "NodeHandle",
            "Program",
            "Project",
            "PropertyAccessExpression",
            "ReferencedSymbolEntry",
            "Signature",
            "Snapshot",
            "SourceFile",
            "StatementBase",
            "StringLiteral",
            "Symbol",
            "Type",
            "TypeParameter",
          ],
          package: "typescript",
        },
        { from: "package", name: ["Effect"], package: "effect" },
      ],
    },
    reason:
      "The typescript package's compiler API and effect's Effect are classes with methods, which no readonly type can narrow.",
  },
  "typescript/switch-exhaustiveness-check": {
    options: {
      allowDefaultCaseForExhaustiveSwitch: false,
      considerDefaultExhaustiveForUnions: false,
      requireDefaultForNonUnion: true,
    },
    reason: "A finite union needs a case for each member and no default to absorb new members.",
  },
  "vitest/no-standalone-expect": {
    options: { additionalTestBlockFunctions: ["it.effect", "it.prop"] },
    reason: "@effect/vitest's it.effect and it.prop run a test, as it does.",
  },
  "vitest/valid-title": {
    options: { ignoreTypeOfDescribeName: true },
    reason: "Vitest/prefer-describe-function-title names a describe by its function, not a string.",
  },
} as const satisfies Record<string, { readonly options: unknown; readonly reason: string }>;
const restrictedGlobals = [
  { message: "Use declared fields and decode incoming values with a Schema.", name: "Reflect" },
  { message: "Use a declared API with named methods.", name: "Proxy" },
  { message: ambient, name: "process" },
  { message: boundary, name: "fetch" },
  { message: boundary, name: "setTimeout" },
  { message: boundary, name: "setInterval" },
  { message: boundary, name: "setImmediate" },
  { message: boundary, name: "queueMicrotask" },
  { message: nondeterministic, name: "Date" },
  { message: nondeterministic, name: "performance" },
  { message: nondeterministic, name: "crypto" },
] as const;

const restrictedProperties = [
  { message: promise, property: "then" },
  ...restrictedGlobals.map(({ message, name }) => ({
    message,
    object: "globalThis",
    property: name,
  })),
] as const;

export default defineConfig({
  categories: {
    correctness: "error",
    pedantic: "error",
    perf: "error",
    restriction: "error",
    style: "error",
    suspicious: "error",
  },
  extends: [cloudflare],
  jsPlugins: [new URL("shell/oxlint-test-inputs.config.mjs", import.meta.url).href],
  options: { respectEslintDisableDirectives: false, typeAware: true },
  overrides: [
    ...scoped.map(({ files, off: scopedOff }) => ({
      files: [...files],
      rules: Object.fromEntries(scopedOff.map((rule) => [rule, "off" as const])),
    })),
    {
      files: ["**/*.{ts,tsx,mts,cts}"],
      rules: {
        "typescript/no-explicit-any": "error",
        "typescript/no-non-null-assertion": "error",
      },
    },
    {
      files: [...testInputs],
      rules: {
        "no-restricted-properties": ["error", ...restrictedProperties],
        "standards-test/nondeterministic-input": "error",
        "standards-test/property-profile": "error",
      },
    },
  ],
  plugins: [
    "typescript",
    "unicorn",
    "import",
    "promise",
    "oxc",
    "vitest",
    "react",
    "react-perf",
    "jsx-a11y",
  ],
  rules: {
    ...Object.fromEntries(
      Object.keys(off)
        .filter((rule) => !isScoped(rule))
        .map((rule) => [rule, "off" as const]),
    ),
    ...Object.fromEntries(
      Object.entries(tuned).map(([rule, { options }]) => [rule, ["error", options] as const]),
    ),
    "no-restricted-globals": ["error", ...restrictedGlobals],
    "no-restricted-properties": [
      "error",
      { message: nondeterministic, object: "Math", property: "random" },
      ...restrictedProperties,
    ],
    "vitest/consistent-test-it": ["error", { fn: "it", withinDescribe: "it" }],
  },
});
