---
name: evolve-standards-python
description: Survey Python projects for patterns that warrant standards changes, discuss real before and after examples, and apply approved changes to the rules and their Python consumers.
---

# Evolve Python standards

Follow [the shared walkthrough](../evolve-standards/SKILL.md) once. Apply
the Python section below to its survey, discussion and verification stages.

## Python evidence and examples

- Locate package roots, the supported interpreter, type checker configuration,
  test discovery and any distinction between pure code and effectful adapters.
  Use the project's locked environment. Resolve imports and decorators before
  treating two spelling matches as the same API.
- Trace external dictionaries, positional tuples and string dispatch through
  a real caller. Compare a schema-decoded record, a discriminated union and
  exhaustive match with the current shape. Check whether a key set is open.
  TypedDict and NewType alone provide no runtime validation.
- Test missing keys, unknown variants, an empty sequence and a mistaken
  Boolean where an integer is required. A frozen dataclass can still contain
  a mutable list. Show how the selected decoder, constructor and field types
  enforce the intended invariant even with runtime assertions disabled.
- Compare parallel lists and zip with records that keep data together.
  Python's strict zip checks lengths during consumption. Demonstrate what
  happens on early exit before relying on it. Keep explicit priority where
  the first matching rule has meaning.
- For a proposed check, include aliases, shadowing and a legitimate dynamic
  input. Use the repository's AST or type-aware checker where appropriate.
  After approval run the configured formatter, linter, type checker and
  affected tests. Use the shared verification procedure for the integrated
  revision. Verify parameterized cases were collected and exercise decoding
  through the public API.
