# TypeScript rule coverage

The [principles](../PRINCIPLES.md) apply to all three profiles. TypeScript uses
[Oxlint](../packages/typescript/src/standards_typescript/config/oxlint.config.ts)
with type information, [syntax rules](../packages/typescript/src/standards_typescript/config/rules/rules)
and the [package graph](../packages/typescript/src/standards_typescript/rules/layering.py).
The [rule examples](../.agents/skills/standards-typescript/examples.md) show
the changes a diagnostic asks for.

| Principle | TypeScript enforcement | Scope |
| --- | --- | --- |
| Reader first | `comment`, Vitest's `prefer-equality-matcher` | Tests compare values directly so a failure shows both sides. |
| Fits in your head | `max-depth`, `max-params`, `max-lines-per-function`, `max-statements` | The limits below apply to functions in source and tests. |
| One form per job | Oxfmt, `plain-class`, `no-else-return`, `switch-exhaustiveness-check` | Each closed union member needs a case. A default cannot stand in for one or follow an exhaustive switch. Open values need a default. |
| Nothing decoded | `bool-field`, `bool-parameter`, `stringly-typed-field`, `json-parse`, `response-json`, `schema-any`, `untyped-parser` | Callers name states and decode outside data. Predicates can return booleans. The syntax checks see written types and cannot follow every alias. |
| A name means one thing | `no-shadow`, `no-redeclare`, `name-each-value`, `glossary` | A standalone write to an initialized local in the same block needs a new binding. A first assignment and a loop carrying state from an enclosing block have different lifetimes. |
| One purpose per item | Package layers and restricted imports | The shell and UI meet through contracts in the core. The nearest package manifest owns a file. |
| Effects run only in the shell | Restricted imports, globals and runner calls, `react-effect-hook` | Return an Effect from core code. UI code runs work in atoms. |
| Data is immutable and ordered | `readonly-members`, `readonly-types`, `module-binding`, `module-collection`, `no-param-reassign`, restrictions on hash collections | Writes to a parameter include its properties. Readonly types support checking at the call site. A write through an arbitrary alias can escape detection. |
| Failure is a value | `throw`, `try-catch`, `parse-and-fallback-exception` | Both core and shell code describe failure with Effect. Wrap a vendor call that can throw with a typed error. |
| Rules are mechanical | `exceptions`, stale exception detection, configuration drift | A scoped allowance needs a reason. Inline disable directives cannot weaken the profile. |
| Tests speak for behaviour | Vitest, `setup-from-helpers`, `starts-own-program`, deterministic input and fast-check profile rules | Declared setup files own hooks. Tests use the shared seed and run count. |

## Access to data

Oxlint rejects explicit `any`, type assertions and non-null assertions.
A constant assertion preserves literal information. It does not claim that
an unchecked value has a different type. The profile rejects `eval` and
access to the global reflection APIs `Reflect` and `Proxy`.

Use dot notation for a known field. A key constrained by `keyof`, an array
position and a dictionary lookup can legitimately select a member at run
time. The compiler requires brackets for index signatures and includes
absence in unchecked indexed reads. A syntax ban on brackets would also
reject these checked uses. The profile does not infer arbitrary aliases or
object identity at run time.

## Shared limits

| Measurement | TypeScript | Python | Rust |
| --- | --- | --- | --- |
| Parameters | 4 | Ruff allows 5. The keyword rule also limits positional arguments. | 4 |
| Nesting | 3 | Cognitive complexity charges each nested decision and caps the score at 10. | 3 |
| Function length | 40 code lines, including immediately invoked functions | Ruff counts statements because a single expression can span many lines. | 40 physical lines with an allowance for a single dispatcher |
| Statements | 20 | 20 | The function length and nesting rules bound the body. |

Oxlint skips blank lines and comments. Rust also checks a separate Clippy
limit of 100 lines. The shorter limit keeps ordinary functions comparable.
A function at the limit passes. The [profile fixture](../packages/typescript/tests/test_typescript_fixtures.py)
exercises the limit and one more for each of the four TypeScript measurements.

Projects can declare [baselines](baselines.md) for size and decision counts.
The same selection and allowance rules apply across languages. Python and
TypeScript measure mutation survivors by function with `checks mutate`.
Neither profile sets a minimum score for ordinary verification. The shared
[measurement format](installation.md#tools-and-measurements) carries zeros and
positive counts alike.
