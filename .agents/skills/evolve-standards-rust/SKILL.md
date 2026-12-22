---
name: evolve-standards-rust
description: Walk through Rust data types and propose or implement Rust standards changes using concrete examples from a Cargo project. Use for Rust rule design, compiler checks and an agreed migration across crates and fixtures.
---

# Evolve Rust standards

Follow [the shared walkthrough](../evolve-standards/SKILL.md) once. Apply
the Rust section below to its survey, discussion and verification stages.

## Rust evidence and examples

- Check Cargo workspace membership, feature sets, lint inheritance, the pinned
  compiler and which test targets run. Inspect the actual Standards revision
  used by the consumer. If available, use the Rust compiler inventory and its
  data review checks. A grep hit is a candidate. Resolve the receiver, impl,
  type aliases and macro expansion before classifying it.
- Trace a choice through a call. Look for methods splitting one enum, bags
  of exclusive options, duplicate stored answers and fixed keys found by
  scanning a table. Contrast genuine priority with one result per key.
  Show an exhaustive match or keyed table and the caller it simplifies.
- Trace the data from Serde to a running value and back to a checkpoint.
  Show the distinction between a typed name and a reference resolved by its
  owner. Test an unknown name, a different owner, malformed data and a
  round trip. A transparent newtype alone cannot validate a reference.
- Check paired vectors, indexed parallel arrays and iterator zip separately
  from Option::zip and equal-size arrays. Sketch a nonempty sequence of
  records when each step needs an expectation. A step can expect no effects.
  Check construction and decoding at each bound, including wrap and saturation.
- For a rule about casts or constant evaluation, compile the example on the
  pinned toolchain. Test signedness, target width and narrowing. For a lint
  exception, prove the accepted expression and reject a similar one nearby.
- After approval run the project's format, Clippy, relevant cargo tests,
  compiler checks and required behavior or replay gates. Exercise integration
  tests with their actual inputs. List filtered or ignored tests separately.
  Preserve the distinction between core decisions and observed evidence.
