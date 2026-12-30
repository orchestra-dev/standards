# Inspect a Cargo workspace

Run `python -m standards_rust inventory PROJECT OUTPUT` from a Standards environment.
Use a separate output directory for each run. The command writes Cargo logs there
and replaces inventory.json only after every build and evidence check succeeds.
The inventory includes audit findings that the Rust profile leaves unenforced.

To check selected rules, repeat `--check` once per rule.

```sh
python -m standards_rust inventory PROJECT OUTPUT --jobs 4 \
    --check bool-storage --check numeric-choice --check serde-bool-codec
```

This form prints one JSON object to stdout. It contains the actual job count,
the number of compiler reports, the requested rules and their distinct project
findings. Paths are relative to the project. This is a direct compiler audit.
The regular Standards run applies project exceptions. The selected audit
skips writing the full inventory and leaves an existing inventory untouched.

The command returns zero for a complete inventory or a clean selection. A finding
in the selection or a failure to establish coverage returns a nonzero status.
Always check the status before using the output. A previous inventory may still
exist after a failure.

Both forms reserve shared CPU slots. `--jobs N` limits Cargo to at most N slots.
Without a limit the command takes the available slots. It waits for one when
all slots are busy. Regular Standards runs use the runner's allocation.

The driver requires the pinned nightly compiler and its rustc development
components. A workspace toolchain must select the same compiler. Cargo checks
all workspace targets with default features and again with all features when
the workspace declares any. The command checks each report against Cargo's
target, manifest, profile and enabled features. It prints separate elapsed
times to stderr for compiling the driver, building each configuration, checking
its evidence and writing the report.

## Data review

See [Rust data guarantees](rust-models.md) for the decisions to make at
each site. Run the full inventory to include the `model-` review candidates.

| Inventory check | Evidence to inspect |
| --- | --- |
| `model-bounded-truncation` | A public constructor collects a prefix at the same limit another constructor checks. Verify whether callers expect strict admission or a partial result such as a page. |
| `model-explicit-mapping` | A one-field type supplies an integer index through `get()` into a complete list of unit variants. Check whether the input is a position or an independent quantity. |
| `model-shared-payload` | An arm binds the same fields in two variants and tests a variant again. Keep distinct actions in separate arms. Use a named mode when the steps are shared. |
| `model-program-roles` | Two fields in a record use the same builder with different final instruction variants. Check whether each role requires a particular ending, nonempty steps and valid jump targets. |
| `model-restored-progress` | A record advances a cursor and increments another field together. Check whether the restored values must agree and compare the next operation with uninterrupted playback. |
| `model-single-winner` | A standard `find` rejects a candidate when `any` row from the same local collection beats it. Check all eligible sets for exactly one winner when nonempty. Include ties, cycles and the empty fallback. |
| `model-threshold-boundaries` | A constant table has ordered integer limits. Check independent expectations for equality, the neighboring value across each change and the final fallback. |
| `model-run-extent` | An inner loop assigns through a mutable item of `cursor.by_ref().take(run.count)`. The cursor comes from outside a loop over a raw array or slice. Check the entire plan against destination capacity and explicit gaps. |
| `model-transition` | A local constructor returns a record with an enum parameter and another wrapped in `Some`. Direct callers supply at least two distinct one-to-one variant pairs. Check whether the destination and effect must travel together. |
| `model-cycle-search` | An iterator search follows `cycle()` without an intervening bound. Check a missing match and whether the input type guarantees termination. |
| `model-ordered-priority` | An unguarded tuple match picks the first of at least three `contains` calls on one binding with distinct unit variants. Check for simultaneous actions and effects before using an ordered search. |
| `model-shared-progression` | Two variants of one enum repeat the same chain through at least three named steps of an inner enum in a single match. Review the common progression and the distinct completions. |
| `model-traversal` | A constant ending in `_ORDER` omits or repeats a member. Check whether it promises a full traversal, a subset or a repeating schedule. |
| `model-keyed-record` | One function reads two map fields of the same owner with the same key binding. Review whether the values describe one configuration. |
| `model-split-choice` | Different methods of one enum supply arguments to one call |
| `model-parallel-sequences` | A record contains multiple growable lists |
| `model-enum-search` | An iterator searches by equality on an enum |
| `model-test-sequence` | A test loops over a decoded vector of records without another top-level check. Try an empty list and a wrong answer. |
| `model-configuration-source` | Different methods pass a fixed setting and a caller-supplied setting of the same type to calls on the same state field. Check a nondefault configuration. |
| `model-lookup-agreement` | Two searches of the same table field differ on whether the value must also qualify. Test duplicate keys in both orders. |
| `model-encoded-field` | A string field is parsed after construction |
| `model-quantity-limits` | One newtype uses both wrapping and saturating arithmetic |
| `model-shared-owner` | A standard `Arc` or its weak pointer appears in a declaration or at a construction or clone site. Check which thread needs it. A direct handoff through a thread or Rayon closure can account for a local binding and its source. |
| `model-collected-iterator` | A function ends in a standard iterator collection and every visible caller immediately iterates it. Check whether stopping early could skip work, reorder effects or delay an error. Exported functions, escaping function values and collections with other uses need separate review. |
| `model-state-clone` | A type derives `Clone`, has a mutable method and lacks a general `Copy` implementation. Check whether two copies can advance live state independently. Snapshots and staged changes can be intentional. |
| `model-iterator-state` | A mapping or folding closure borrows captured state mutably or exclusively. Check step order, early termination and what survives a failure. |
| `model-optional-cases` | A record carries several optional fields |
| `model-text-identity` | A string wrapper has a public constructor field |
| `construct-expr-cast` | A cast lacks proof of lossless widening in a public constant helper |
| `model-derived-field` | An enum field is compared to a choice computed by a branch |

The `model-` reports select candidates for review. Each needs a caller and a
behavioral test to establish the relationship. The cast check uses compiler
evidence at the exact expression. A cast in uncompiled code retains the
source diagnostic. `zip-pairs-by-position` checks the types of both sequences
and permits equal-length arrays, `Option::zip`, integer range counters and direct
pair comparisons. A loop can zip `iter_mut()` with incoming values when its
only statement writes through the destination binding. The counter overflow
check still applies.

[Traversal guidance](rust-models.md#make-the-result-of-a-traversal-clear)
covers three enforced checks. `iterator-result-loss` detects standard
`Result` items consumed by `flatten` or returned to `flat_map`, and direct
`Result::ok` conversions used to skip items or end a search.
`fold-accumulator` checks a wildcard accumulator in `fold` or `try_fold`.
`map-last-state` checks a direct `map` followed by `last` when the closure
borrows captured state mutably or exclusively. Other such borrows in
`map`, `filter_map`, `flat_map`, `fold` and `try_fold` prompt review only.
Review helpers, moved state and interior mutation separately.

For `repeated-function-or-chain`, the compiler can distinguish different
named types in the same local generic method or in `Option::is_some` and
`Option::is_none`. It checks the whole chain for a run of four equal
input types, including runs that start after the first call. Type aliases
resolve to their underlying type. Keep the finding for missing or
conflicting evidence, macro expansions and custom dereferencing.

Configuration review pairs calls within a compiled crate. It follows the
first argument or receiver through fields of `self`, simple destructuring
and a local clone. It compares associated constants and `Default::default`
with method parameters and their fields, including settings passed inside
a request. Check intervening mutations, helper calls, conversions and
deliberate resets separately.

Lookup review groups standard `iter().find(...)` searches by the compiler
identity of the field, across crates in one Cargo build. It compares
equality on the first element of a pair with the same kind of comparison
followed by a test on the second element. It cannot establish whether
duplicates are reachable or whether order defines priority.

Test review starts at a function marked `#[test]` and follows direct TOML or
vector file decoding to a single top-level loop over a vector of local
records. It skips tests with other top-level expression statements.
Check helper functions, nested groups, setup and custom decoders separately.

Program review looks for calls returning the same single-field wrapper
around a vector of the enum used for the last argument. Inspect the builder
to see how it uses that argument. Progress review follows `Option::map`
when a call advances one field and the closure rebuilds the same record
with another field increased by one using saturating or wrapping arithmetic.
Both bindings must come from the same pattern. Check other encodings,
indirect calls and independent clocks separately.

Winner review recognizes direct comparisons and calls using both row
bindings. Run review follows direct writes and a field on the outer row.
Check other selection helpers, iterator chains and bulk copies separately.
These findings cannot establish which combinations are reachable, which
tests ran or whether a caller has already validated the data.

Transition review follows direct local calls with known variants.
An unknown argument or a pair that varies independently removes the
candidate. Check callers in other crates and calls through function
pointers separately. Cycle review follows standard iterator methods
`find`, `find_map`, `position`, `any`, `all` and `skip_while` through
immutable bindings and simple steps such as `copied` and `map`. Check
custom iterators and searches split across functions separately.

Prefix review follows a single vector or generic parameter through
standard `take` and `collect`, with an optional `into_iter`. It pairs a direct
length guard returning `None` or `Err` in the same implementation with the
same constant, const parameter or integer literal. Check the contract at
the caller even when the method name mentions truncation.

## Admission checks

| Check | Evidence |
| --- | --- |
| `bool-bound` | Inline comparisons, logical expressions and `matches!` passed as arguments or field values carry an unnamed choice. Named predicate calls, local conditions, assertions and integer conversions pass. The compiler distinguishes primitive integer complement from Boolean negation. |
| `guard-fallback` | An unguarded arm can repeat the guarded pattern with bindings replaced by wildcards. An alternative in an or-pattern can supply the fallback. Keep constants distinct from bindings and review intervening cases separately. |
| `shared-owner` | A standard `Rc` or its weak pointer appears in a declaration or construction. Give each value one owner and pass a borrow, key or index. |
| `choose-default` | An `Option` or `Result` can use a direct field or a borrow of that field as its default. Calls and field reads through a custom `Deref` keep the finding. |
| `construct-macro` | Workspace macros can generate types and implementations. Test comparisons must resolve to the corresponding standard `assert_eq!` or `assert_ne!` macro. Give `assert!` a message when checking ordered bounds, range membership or sensitive values. Test doubles can panic on an unexpected call. |
| `impl-trait`, `type-param`, `construct-item-impl-type` | Count distinct implementations of the same trait across the workspace, including test targets. Keep generic bounds and associated types for two or more implementations. Extension traits can add methods to a library type. |
| `bool-literal` | A dependency can require a Boolean parameter. Check the declared input type so a generic argument such as `Some(true)` still prompts review. Keep literal results in predicate arms, trait methods and constant callbacks. |
| `ord-host` | Look for keys in standard ordered maps and sets, heap entries, records compared or sorted directly, and fields whose containing type derives order. Check every workspace crate and test target. Enum comparisons, casts, sorting and selection of an extreme key still prompt review of declaration order. |
| `tuple-ours` | Keep borrowed pairs, library trait signatures and direct parser alternatives. An iterator can send a pair directly to `unzip` or collect it into a map, including through `Some` and `Ok`. Stored rows need named fields. |
| `hash-order` | A loop, positional search, ordered callback or sequence construction consumes the arbitrary traversal of a standard `HashMap` or `HashSet`. |
| `threshold-order` | A first-match search of a local constant array or slice has a repeated or reversed integer limit. Upper bounds must increase strictly and lower bounds must decrease strictly. |
| `constant-fallback` | A constant initializer or a local helper it calls directly matches `T::new(integer)`, returns the successful value unchanged and replaces `None` or `Err(_)` with a named constant. |
| `exhaustive-traversal` | A constant named `ALL` or beginning with `ALL_BY_` omits or repeats a member of a closed unit enum. Check the evaluated array or slice against the variants, independent of order. |
| `select-before-call` | An immutable local integer, Boolean, character or fieldless Copy enum selects one constant Copy argument. All unguarded arms call the same inherent method on the same mutable receiver with the same generic arguments and other inputs. Methods that observe the caller's location are excluded. |
| `required-fixture` | A test returns success after a negative `Path::exists`, `is_file` or `is_dir` check before a later standard file or directory read. The compiler follows immutable names and pairs of negative checks in a top-level guard. It skips `#[should_panic]` tests and does not follow reads into helpers or closures. The syntax rule separately checks `let … else` skips. |
| `discarded-result-error` | A default loses an error, or `_ = call()` or `let _ = call()` discards a fresh Result from a directly written function or method call. Handle the failure before discarding the successful value. Check macro expansions separately. |
| `domain-arithmetic` | A method or qualified call to a standard local `Add` or `Sub` implementation, or multiplication, division, remainder or arithmetic assignment on that same ordered pair of concrete local operand types |
| `keyed-table` | A direct equality search by parameter over a constant table with each local enum key exactly once and derived equality |
| `duplicate-fixture-enum` | Two unit enums in a test build have matching derived decoders, order, names and exhaustive two-way conversions |
| `filter-map-conversion` | A standard iterator drops failed integer conversions through `Result::ok` |
| `partial-byte-record` | A raw byte slice parameter is split into records and its remainder discarded |
| `narrow-zip-counter` | An open byte or word counter is paired with a slice, vector or array without a sufficient length proof |
| `checked-vector-escape` | A fallible wrapper constructor compares its vector's length and its public API permits resizing |
| `cloned-wire-vector` | The derived serializer converts a newtype to its stored vector through a direct field projection |
| `redundant-option-default` | A named optional field in a derived TOML fixture has only a plain default |
| `model-optional-guard` | A condition checks simultaneous presence of multiple fields on one value |
| `model-optional-order` | A flattened array collects multiple optional fields from one value in order |

Within each Cargo feature build, compiling one implementation for multiple
targets counts once. The compiler identifies a trait by its defining crate,
item path and source location. Aliases refer to the same trait. Two traits
with the same name in different modules keep separate counts.

For a literal array converted directly to a standard `BTreeMap` or `HashMap`,
check the whole array. A single row needs no duplicate check. Multiple
rows need distinct integer literals or distinct unit variants of one enum
with derived equality and order. Macros, attributes, nested tuples and
incomplete evidence keep the array under review.

Call selection, lossless constant widening, predicates,
ordered keys, borrowed pairs, map pairs and previous fields require one observation at the
written site per report and agreement from all targets compiling that file.
Importing a dependency does not make the importing target responsible for
the dependency's sources.

Predicate proofs must cover the complete expression. This keeps a
predicate used as a receiver visible when the enclosing method returns
a Boolean at the same starting position. A custom `matches!` or overloaded
`!` cannot supply the proof.

The order check follows concrete standard iterator types through common
adapters. It checks sequence collection and extension, `for`, `for_each`,
`try_for_each`, `next`, `nth`, `last`, `find`, `find_map` and `position`.
Lookup, membership, counting and a complete collection into a tree stay
available. The order check recognizes an immediate standard `sort` or
`sort_unstable` on the same fresh vector. Sorting cannot repair a selection
or numbering already based on hash order. The mutation checks still apply.
Review opaque iterators, custom adapters, tie breaking, callback effects
and other reductions separately.

The threshold check follows standard `iter().find(...)` calls with one
comparison between an integer field on the row and an immutable local
integer or a by-value `const fn get` on a single-field value. It uses
compiler-evaluated values, including signed and target-sized integers.
Review compound predicates, generic or unevaluated constants, other
accessors and runtime tables separately.

The constant check reports the fallback even if today's numbers fit.
It covers unguarded two-arm matches on inherent constructors, including
in static and associated constants. Check deeper call chains, other
constructor names and computed replacements separately. Runtime use
alone does not trigger the check.

Traversal checks use compiler values for non-generic constants, including
associated constants, aliases and repeated elements. Use a separate test
for generic or unevaluated lists, payload variants, open enums, other names
and runtime construction. Verify the promised order independently.

Inspect guards first, ambiguous declarations next and ordered collections last.
The sequence inventory includes loops over vector fields, regardless of field name.
A field can legitimately hold zero effects. A test promising a comparison needs
to establish that at least one comparison actually runs.

The project-specific canonical encoder checks follow direct calls through known
containers and derived records. `canonical-unordered` identifies hash maps and
sets. `positional-omission` reports conditional omissions. `checkpoint-tag`
checks the one-byte checkpoint tag. Identity tags have a different capacity.
Custom serializers and indirect calls need a separate test. A direct indexed
read of a prefix or one word does not claim to consume a complete record stream.
