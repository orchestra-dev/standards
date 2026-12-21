---
name: evolve-standards-typescript
description: Review TypeScript or TSX code against project standards, show before and after examples in chat, and implement approved changes in TypeScript rules and consuming packages.
---

# Evolve TypeScript standards

Follow [the shared walkthrough](../evolve-standards/SKILL.md) once. Apply
the TypeScript section below to its survey, discussion and verification stages.

## TypeScript evidence and examples

- Locate the workspace, lockfile, project references, actual tsconfig and
  active lint profile. Check strict nulls, optional property semantics and
  indexed access. Resolve imports and inferred types before classifying a cast.
- Follow untrusted JSON through decoding to state and rendering. Compare
  several optional fields with a discriminated union and exhaustive switch.
  Demonstrate a case the compiler rejects and a bad JSON payload the decoder
  rejects. A type assertion or brand alone never validates input at runtime.
- For one result per closed key, consider a literal checked with
  `satisfies Record<Key, Value>`. Distinguish open dictionary lookup and
  ordered priority. Compare parallel arrays to a readonly array of records,
  or `readonly [Step, ...Step[]]` when at least one step is promised.
  Check empty input, sparse arrays, mutation through aliases and legitimate
  empty output.
- In UI code, separate derived display data from independently changing user
  input and async status. Compare the current consumer with one that only
  receives valid states. Preserve external protocol and persistence formats.
- For proposed lint checks cover aliases, TSX and a legal counterexample.
  After approval use the workspace's package manager and configured type
  check, linter, tests and build. Confirm compile-time negative fixtures are
  included in a project and that runtime tests exercise the decoder.
