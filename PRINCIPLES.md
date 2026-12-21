# Principles

Every rule serves one of these. A rule that serves none is not adopted.

1. **Reader first.** No comments: rename, type or restructure the code instead. A failed assertion shows both values it compared.
2. **Fits in your head.** A function is understood from its own text.
3. **One form per job.** Each task has one idiom.
4. **Nothing decoded.** States have names and data has declared types. See [Rust guarantees](docs/rust-models.md). Outside data is decoded once, by a schema. In a Python pipeline, encode and decode in memory with `encode(Json(Config))` and `decode(Json(Config))` from `std.codec`. Read files with `source >> read(Json(Config))` and write them with `config >> write(Json(Config)) >> target` using `std.files`. When passing work to another process through `std.runtime.run`, let the runtime transport the arguments and result.
5. **A name means one thing.** No reused bindings; one word per term.
6. **One purpose per item.** A package, module or function does one job, and a package belongs to one layer.
7. **Effects run only in the shell.** The core takes and returns data. It may return an effect description whose type declares its failures and requirements, and only the shell runs it. The shell and the UI make few **decisions**; logic moves to the core.
8. **Data is immutable and ordered.** No mutation, and no hash-ordered iteration.
9. **Failure is a value.** The core returns failures; it never throws.
10. **Rules are mechanical.** A rule is a check a tool runs. A rule is relaxed only by an exception, never in place.
11. **Tests speak for behaviour.** Behaviour lives in tests, names and types, not in prose; research lives in issues.

## Exceptions

An exception's reason starts with an allowance and says how the case meets it. Avoiding a fix is never an allowance. Whether an exception fits its allowance is a reviewer's call, the one place the rules need judgement.

The allowances: `shell-effect`, `pure-package`, `external-caller`, `interpreter-only`, `third-party-shape`, `loading-convention`, `inherited-signature`, `equivalent-mutant`, `transactional-copy` and `receiver-owned-trait`.

For Rust `state-clone`, a `transactional-copy` exception names the private candidate and where it commits after success. Name a failure test that compares each carried value with its value before the call. The reviewer checks that the candidate cannot escape before commit.

A Rust `receiver-owned-trait` exception lets the crate that needs a pure operation define the trait when an enum would force that crate to depend on its caller. Name the receiving crate, the production implementation in another crate and the dependency the trait keeps out. Apply the same reason to the declaration, implementations and bounds, including `api`. Test doubles alone do not qualify. Keep host effects in the shell.

Python design reviews apply these principles to class ownership, schema mappings, dispatch and traversal. [Review examples](docs/python-design-review.md)

The [TypeScript coverage table](docs/typescript-parity.md) maps each principle to the checks that enforce it and compares the three languages’ limits.
