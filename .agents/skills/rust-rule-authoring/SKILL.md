---
name: rust-rule-authoring
description: Propose and implement shared Rust standards rules from real project code. Use when mining a Rust adopter for modeling principles, deciding what a lint can establish, or turning an accepted principle into a tested Standards rule.
---

# Author a Rust standards rule

## Present each proposal

Start from code in an adopter. Read the declaration, the caller that relies on it, and any input boundary involved. Link the source. Check the shared Rust rules and their fixtures for existing coverage. If a related rule exists, show the case it catches and the gap that remains.

For **each** suggestion, give the reader:

- **Principle.** State the relationship that belongs in the model. Identify the invalid state, lost information, or repeated obligation that justifies a shared rule. Connect it to the repository’s [principles](../../../PRINCIPLES.md).
- **Before.** Show the smallest Rust snippet that preserves the decision. Walk through one concrete value the current code accepts, discards, or checks repeatedly.
- **After.** Show the smallest usable replacement. Walk through the same value again. Explain what the compiler guarantees, what still takes runtime validation, and any change to a caller or wire format. Label reduced or illustrative code.
- **Detection boundary.** Identify the syntax or type evidence a checker can actually verify. Give a similar legitimate example that should pass. Distinguish measured occurrences from coverage inferred from a pattern.

For a suggestions request, deliver proposals. Implement the principles the user selects. Carry an explicit request to land them through verification on main.

## Calibrate the examples

Suppose a reader panics when exactly one of two pad samples exists. The fields themselves allow that state.

**Before**

```rust
struct Playback { current: Option<Pad>, previous: Option<Pad> }
```

**After**

```rust
struct Playback { pad: Option<Samples> }
struct Samples { current: Pad, previous: Pad }
```

With the first shape, a current sample can exist alone. With the second, constructing a present observation requires both samples. A decoder for a flat external fixture may still receive a partial pair and return an error. Two adjacent optional fields alone give insufficient evidence for a diagnostic.

Apply the same reasoning to other cases. A payload needs a field only if it carries information after decoding. For a bounded quantity, ask whether the range alone identifies it or whether callers must distinguish two quantities with the same range. Add a constructor only when it performs a needed conversion or preserves an existing API.

## Implement the accepted check

For a shared ast-grep rule, follow neighboring files under `packages/rust/config/rules`. Put the diagnostic in `rules/<id>.yml` and matching cases in `tests/<id>-test.yml`. Point the diagnostic at the decision the author can change. Make its advice usable in adopters with different type names and APIs.

Test the motivating form, the proposed replacement, and the nearest legitimate lookalike. When the matcher depends on identity, test a different owner, type, or shadowed binding as applicable. Limit the diagnostic to cases the matcher can distinguish. Run the full Rust rule suite from the Standards root with the project’s pinned executable:

```sh
ast-grep test -c packages/rust/config/rules/sgconfig.yml --skip-snapshot-tests
```

Scan the motivating adopter with the new rule enabled. Inspect actual findings and report what the scan covered. ast-grep fixture tests check matching; compile or exercise the replacement separately when its Rust or runtime behavior is in question.

For delivery, use the current [repository commands](../../../README.md) and [queue proof procedure](../../../docs/outcome-retention.md). Report the tested scope and whether the rule is proposed, on a branch, or merged.
