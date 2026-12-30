---
name: standards-rust
description: The standards' rules for Rust code. Use whenever you write or edit Rust code.
---

# The Rust standards

`checks skills` writes this file from the rules the project enables; change a rule, then rerun it. Each rule's failing and passing example is in [examples.md](examples.md).

## Naming

- Name stored states and choices in your own API. Keep direct predicate answers and guards, constant callbacks, trait results, test inputs and Boolean parameters required by a library. (`bool-literal`)
- Name a computed constant. Keep compile-time assertions beside the generic code whose bounds they check. (`construct-expr-const-block`)
- Name the value or use `let _ =` for an unused infallible result. Propagate errors first, as in `let _ = save()?;`. (`construct-expr-infer`)
- discard a value with `let _ = value;`; keep `drop` for a named value whose resource it releases early, as in `drop(guard);`. `let _ =` is then the one discard idiom, and `drop` keeps one meaning: releasing a held resource early. (`drop-discard`)
- discard a value with `let _ = value;`. `let _ =` is then the one discard idiom, and `drop` keeps one meaning: releasing a held resource early. (`drop-fn`)
- Use at most three words for one operation or value. Preserve external labels and descriptive test names. A product can name its two fields with `And`. Split distinct enum cases joined by `Or`. (`name-words`)
- Use `is_`, `has_`, `can_`, `should_` or a standard predicate verb such as `contains` or `intersects`. Borrow inputs immutably. For a state change, name the operation and its outcome. Preserve the order of calls. (`predicate-name`)

## Immutability

- keep the array immutable: bind it with `let`, pass it by value or by `&`, and build a changed copy with `map` instead of writing into it. An immutable array keeps its count a fact the compiler checks, and a changed value flows forward as a new array. (`array-value`)
- Give state changes a named method on the owner. A `&mut self` method can replace its own state or update a slot. A trait default can commit a replacement of type `Self`. Write through the binding returned by a checked lookup or the destination of an `iter_mut()` zip. Keep local accumulators in the loop that advances them. (`assign-field`)
- write a `const` (`construct-item-static`)
- write a `const`, and pass changing state as a value (`construct-item-static-mut`)
- bind the whole value by name, `number @ 3`, and pass it on instead of changing it. An immutable binding keeps the matched value whole, so the arm passes it on without rebuilding or cloning it. (`ident-at`)
- Reuse a `String` buffer when reading lines in a loop. Collect into a vector before a stable sort. Build other collections with literals or iterators and strings with `format!`. Preserve the first error and the policy for duplicate keys. (`let-mut`)
- match a shared reference, `&pat`, or bind by value; to change state, call a `&mut self` method on its owner. A shared borrow keeps the match read-only, so a value changes only through its owner's methods. (`shared-pattern`)

## Control flow

- Pass a named predicate result directly. Bind intermediate conditions locally. Give a choice that travels a named type instead of passing an inline comparison or logical expression. Keep assertions and integer conversions direct. (`bool-bound`)
- Use an iterator adapter for a sequence. Keep `break` for polling, state walks and streams such as `reader.lines()` that stop when a receiver closes. (`break`)
- Use a literal, path, direct field or borrow of a field. Defer computed defaults with `unwrap_or_else` or a match. Check for custom `Deref` calls. (`choose-default`)
- For a fixed destination, select the value and write once, as in `self.mode = if ready.is_set() { Mode::Run } else { Mode::Wait };`. Preserve the order of the condition, receiver, key and value. Name separate steps when any of them has effects. (`conditional-same-target-subscript-assign`)
- Use one `match` for mutually exclusive cases of a stable value. When both actions can run, name the independent predicates and preserve their order. Check whether the first action changes the second decision. (`consecutive-if-same-variable`)
- move the block into a function and leave it with its value, or branch with `match` (`construct-expr-block-labeled`)
- Use an iterator adapter for a sequence. Keep `continue` in a polling loop, a state walk or a `while let` that drains a pull source. (`construct-expr-continue`)
- write a `match` with an arm per case; an `if let` with no `else` stays allowed. The number of branches then decides between `if let` and `match`, not taste, so a two-way decision is always a `match` with every arm written out. (`construct-expr-if-let`)
- Use the tail expression for the result and `?` for propagation. A guard at function or loop scope can return early with `if done { return; }` or `let Some(x) = input else { return None; };`. (`construct-expr-return`)
- iterate with an adapter chain or a `for` over an iterator (`construct-expr-while`)
- Iterate a sequence with `for`. Keep `while let` for pull sources and parsers that inspect or advance the same iterator in the body. (`construct-expr-while-let`)
- name the value in a `const` item and match on the constant (`construct-pat-const`)
- match on a reference, `match &value`, and bind the name plainly (`construct-pat-ident-ref`)
- Match named enum variants for stored choices. Use a Boolean pattern for an immediate `let ... else` guard. (`construct-pat-lit-bool`)
- use a single `return value` for a guard and a `match` for other branches (`construct-stmt-let-else`)
- bind the value where it is computed, `let name = value;` (`construct-stmt-let-uninit`)
- then_some evaluates its argument even for rejected items. Check side effects, moves and borrowing before splitting. (`filter-map-selection`)
- match the lookup itself, `match index.get(&key) { Some(entry) => use_entry(entry), None => miss(key) }`; when only presence matters, test `index.contains_key(&key)` (`get-then-none-check`)
- Add the tested value to the match subject, as in `match (mode, phase)`. Keep guards that use a binding or test a runtime limit. (`guard-bound`)
- Repeat the guarded pattern with unused bindings replaced by `_`. An unguarded alternative can include that shape alongside other cases that share its result. (`guard-fallback`)
- Use `if` for two outcomes distinguished only by a condition. Keep a match that names cases or selects among several ordered guards. (`guard-only`)
- Match literal values directly, as in `Some(0)`. Use a range pattern for an integer or character bound. For an ordered type such as Duration, compare the bound value inside the arm. (`guard-pattern`)
- Match a stable scrutinee directly when the alternatives are constants or patterns. Keep priority-ordered conditions and runtime thresholds together. (`if-chain`)
- negate the condition and drop the empty block, `if !ready { wait() }` (`if-pass-else-action`)
- Use an exhaustive match or keyed data when each enum key has one answer. The compiler checks a direct equality search by input over the complete constant table. Preserve ordered search when several rows can qualify and priority determines the result. (`keyed-table`)
- match a slice pattern, `match args { [name, value] => .., _ => Err(..) }`, which checks the count and binds the items in one step (`len-arity-raise`)
- Use the operator when it compares the same operands through the same trait. For example, compare two u8 values with `a == b`. Preserve borrowing and iterator consumption. Give a distinct operation a name that states what it tests. (`lift-eq`)
- move the `loop` into an actor's `run` fn whose body is the `loop`, after at most one `let mut state`; iterate a list with `for item in list { .. }` or an adapter chain. Every actor's `run` then reads the same, take the next input and hand it to a method, and the decisions sit in those methods as `match`es where the rules see them. (`loop-position`)
- take one input per turn, a `select!`, a `match` of a `select!` or one awaited call, as in `let msg = inbox.recv().await?;`, then handle it with one call such as `self.on(msg)` or one `match`. One input and one handler per turn keep the loop free of logic, so each decision is a `match` in a method where the rules see it. (`loop-turn`)
- give `matches!` a place or a call and a pattern of the value's shape, `matches!(event.kind(), Kind::Done)`; put a condition in the pattern's `if` or in the `if` around it (`matches-form`)
- Map a quantity to a different concept with an explicit match or a table named for the relationship. Use a list of all variants for traversal or for an actual position. (`model-explicit-mapping`)
- When the first eligible row wins, put keys and actions in priority order and select the first match. Keep separate steps when several actions can run or checking a key has effects. (`model-ordered-priority`)
- When competing rules must pick one winner, check every reachable nonempty set of eligible rows for exactly one winner. Test ties, cycles and the empty fallback. Keep first-match priority and cumulative effects separate. (`model-single-winner`)
- take the values rather than `Option`s as parameters, so callers settle the absence once; or match them together, `match (left, right) { (Some(left), Some(right)) => .., _ => .. }` (`multi-none-or-chain`)
- bound the range with integer or char literals, `1..=3` or `'a'..='z'`, or with constants, `bounds::LOW..=bounds::HIGH`; compare a float or a string with a comparison in the arm's body. Integer and char intervals let Rust check the arms for exhaustiveness, which it can't do for a float range. (`range-pattern`)
- When a plain local choice selects one constant Copy argument for the same method on the same receiver, select the argument first and call once. Preserve evaluation order and the lifetime of the matched value. (`select-before-call`)
- write `..` directly in a slice, tuple, tuple-struct or struct pattern, `(first, ..)`; bind the rest by name only in a slice, `[first, remaining @ ..]` (`slice-rest`)
- Bind the payload with `match` or `if let` when the branch needs it. Test presence directly when only presence matters. (`ternary-none-comparison`)
- bind the chosen value once, `let port = given.unwrap_or(Port::DEFAULT)`, or write a `match` whose `None` arm computes the default (`verbose-none-default`)

## Functions

- write the work as an `async fn` and await its call, or run it alongside with `tokio::spawn(async move { .. })`. An `async fn` keeps async work visible as a named function whose signature says it waits, so spawned work is either an awaited call or a block handed to `tokio::spawn`. (`async-block`)
- Pass a closure directly to a function or method, or bind a local helper and call it in the same scope. Name stored or returned behaviour. (`closure`)
- Use one expression for a direct projection or predicate. Give a multi-step decision a name and pass that function. For ordered actions write a loop that shows when each action runs and how it can fail. (`closure-block`)
- Annotate an immutable name or wildcard on a local closure, as in `let keep = |_: &Row| true`. For other closures, omit the annotation or use a named function. (`closure-param`)
- write the work as an `async fn` and pass it by name, as `map(fetch)` (`construct-expr-closure-async`)
- write a plain closure (`construct-expr-closure-static`)
- call a safe API that does the same (`construct-expr-unsafe`)
- drop the `extern` and its ABI string (`construct-item-fn-extern`)
- write `self`, `&self` or `&mut self` (`construct-item-fn-receiver-typed`)
- write the function without `unsafe` (`construct-item-fn-unsafe`)
- take a slice of the values (`construct-item-fn-variadic`)
- Generate structs, enums and implementations in workspace macros. A macro can also stringify a captured name. Use a function for ordinary computation. (`construct-item-macro-rules`)
- Use workspace macros for types and implementations. Use comparison assertions in tests. Use `assert!(a.ne(b), "context")` or `.eq(b)` to compare sensitive values without printing them. Keep a message on ordered assertions. Tests can exercise unit vectors, panicking doubles and unwinding inside `catch_unwind`. (`construct-macro`)
- Split a long function into named steps. Keep a single dispatch or a destructure and rebuild that changes a type parameter together. (`fn-lines`)
- split it into two methods, one that reads the value from `self` and one that takes it as a plain parameter, so each caller says which it means (`optional-param-self-getter-fallback`)
- put `#[tokio::main]` only on the binary's `async fn main`, and call the other fn from it (`tokio-main`)

## Types

- write the length as an integer literal, `[u8; 32]`, or name it as a constant, `[Provider; COUNT]`. A length in the type makes the count a compiler check, as `[Duration; 4]` does for a four-step schedule; a list whose length is incidental stays a `const` slice, `&[T]`, so no one counts it by hand. (`array-type`)
- Name stored choices with an enum. Keep scalar predicate results, library trait signatures and explicit type arguments in test assertions that exercise Boolean inputs. (`bool-position`)
- Store the keys for membership or represent retained cases with a named enum. (`bool-storage`)
- pass the bounded value directly. Validate when converting a raw number or narrowing to a different range. (`bounded-value-recheck`)
- enforce the variant's range in its payload type or validate a private representation on every construction path. Test construction and deserialization at the last accepted and first rejected values (`checked-variant`)
- Expose slices so callers can replace elements while the owner preserves its checked length. (`checked-vector-escape`)
- Use `Result<(), E>` for a fallible action and propagate its error with `?`. Name ordinary outcomes in an enum. Use `bool` for a read-only question such as `is_empty`. (`choose-unit`)
- Serialize the vector newtype directly. Keep the fallible conversion on decode. (`cloned-wire-vector`)
- Reject invalid authored quantities during constant evaluation. Pass checked values to constructors. Apply a specified default or saturation explicitly when reading the input. (`constant-fallback`)
- Derive standard value traits, serde serialization, thiserror's `Error` and `enum_map::Enum` for total map keys. Write other behaviour as a function. (`construct-derive`)
- Use `From` or `TryFrom`. A publicly reachable const helper can widen its single integer argument directly when the conversion is lossless on every target. Local macro expansions follow the same rule. Derive range sizes from the bounded type’s `COUNT`. (`construct-expr-cast`)
- call the item through its type or trait path, `Type::item` or `Trait::item` (`construct-expr-path-qualified`)
- borrow with `&` or `&mut` (`construct-expr-raw-addr`)
- Keep iterator item types and associated bindings required by trait methods or shared workspace bounds. Name a concrete result for a local operation. (`construct-generics-assoc-binding`)
- pass an integer dimension or checked bound by name or literal. Pass ordinary choices as runtime arguments (`construct-generics-const-arg`)
- use const parameters for dimensions, capacities and checked ranges. Pass tuning values as function arguments (`construct-generics-const-param`)
- call the named fn of ours directly in place of the parameter the bound constrains, and pass it owned values (`construct-generics-hrtb`)
- Write a direct bound on the item's own type parameter inline. Use `where` for a projection or an outer parameter. (`construct-generics-where`)
- drop the `= value` and map the variant to its value in a `match` (`construct-item-enum-discriminant`)
- Keep associated types required by standard and library traits or by a workspace trait with multiple implementations. Use a concrete result for one local operation. (`construct-item-impl-type`)
- implement only traits that are safe to implement (`construct-item-impl-unsafe`)
- name the fields in a struct with named fields; a struct of one unnamed field, a newtype, stays allowed (`construct-item-struct-tuple`)
- Use a unit struct as an explicit or inferred type argument, an empty fold state, a trait implementor, a serializable marker or a single failure reason. Give stored data named fields. Group distinct failure reasons in an enum. (`construct-item-struct-unit`)
- Keep a trait when several workspace types implement the contract, including test doubles. An extension trait can add methods to a library type. Prefer inherent methods for a single local implementation. (`construct-item-trait`)
- Use the original name for a plain type and a newtype for a distinct role. An alias can name a concrete instantiation or a callback with an explicit lifetime. (`construct-item-type`)
- write an enum with a variant per case (`construct-item-union`)
- Use `impl Fn`, `impl FnMut` or `impl FnOnce` for a callback. Name a closed choice in an enum. A function pointer can refer to an enclosing type parameter. (`construct-type-fn-ptr`)
- Expose the concrete result or name its cases. Return `impl Iterator<Item = T>` for a lazy sequence and `impl Fn` for a callback. Collect only when the caller needs storage. (`construct-type-impl-trait-ret`)
- Write local types explicitly. Let the iterator determine the item type in `collect::<Vec<_>>()` or `let rows: Vec<_> = iter.collect()`. A turbofish may name just the part that needs disambiguation. (`construct-type-infer`)
- Use `T::Item` when one bound identifies the associated type. Keep qualified projections in type aliases. (`construct-type-path-qualified`)
- use a reference, `&T` or `&mut T` (`construct-type-ptr`)
- Write `+` and `-` for total operations on concrete local domain values. Configure exact ordered Clippy operand pairs and keep other arithmetic explicit. (`domain-arithmetic`)
- Deserialize the domain enum directly when both mappings preserve every variant and its wire name. (`duplicate-fixture-enum`)
- Borrow callbacks with `&dyn Fn` or `&mut dyn FnMut`. A callback alias can name the lifetime of its captures. Use a concrete type for one implementation or an enum for a closed choice. (`dyn`)
- Give stored tuple components names. Use positional access inside the owner and for standard types with public fields. Destructure a standard method's result when both parts matter. (`field-position`)
- Collect checked conversions into a Result and propagate the failure before using the sequence. (`filter-map-conversion`)
- Keep library contracts, extension methods, blanket implementations that group bounds and workspace traits with several implementations. Prefer an inherent method for one local implementation. (`impl-trait`)
- Use `impl IntoIterator` for lazy input and `impl Fn` for callbacks. Keep library writers, parsers, borrowed views and debug formatting generic. A workspace trait can group bounds or select among multiple implementations. (`impl-trait-arg`)
- Use the bounded type directly for interchangeable values. Give distinct roles their own newtypes over the shared bounded type. Enforce the same range during construction and decoding. (`integer-wrapper-range`)
- Name the lifetime a view carries through a reference or another view. Preserve static bounds, Serde input lifetimes and distinct mutable borrows. Elide lifetimes Rust can infer, as in `fn first(x: &Row) -> &Name`. (`lifetime`)
- Name lifetimes that connect a view to its data, select one borrowed input, or bind an item borrowed by an `impl Trait` argument. Use `'_` where elision works. (`lifetime-param`)
- Choose the active configuration at the boundary. Use it for admission, restoration and the next operation on the same state. Exercise a contrasting configuration and keep independent variants selectable. (`model-configuration-source`)
- Validate executable data for each role at construction and decode. Use checked types for distinct guarantees such as a finite sequence and a loop. Check empty programs, endings and jump targets. Share the interpreter. (`model-program-roles`)
- Derive redundant progress from the authoritative position or check agreement when restoring against the current program. Preserve saturation and wraparound. Test the next step and keep independent clocks separate. (`model-restored-progress`)
- Check where the value crosses a thread boundary. Otherwise give it one owner and borrow it or pass a key. (`model-shared-owner`)
- When variants share a payload and processing steps, carry their distinction in a named mode field. Keep separate cases when their invariants or operations differ. (`model-shared-payload`)
- When states share a progression, define the next step on the sequence type. Let each enclosing state decide what completion means. Preserve distinct paths that skip or reverse steps. (`model-shared-progression`)
- Review whether two independent copies advance the same live state. Keep snapshots and copies used to stage a change until it succeeds. (`model-state-clone`)
- When a transition fixes both a destination and a one-time effect, name the transition and construct both together. Keep independently variable effects separate. (`model-transition`)
- Bound the counter or enumerate and convert each index with a checked conversion. (`narrow-zip-counter`)
- Store and encode the named cases of a choice in data fields. (`numeric-choice`)
- give each alternative an enum variant, including the empty case when meaningful. Validate separate wire fields when decoding external data. (`optional-fields-exclusive`)
- group the required fields in a struct and make the whole value optional. Validate separate wire fields when decoding external data. (`optional-fields-together`)
- Derive order for newtypes and for ordered keys, including keys in generic wrappers. Preserve ordering required by a containing derive. An explicit comparison, first or last key selection, or integer cast still depends on variant order. Use a domain rank for priority and an explicit mapping for numeric identity. (`ord-host`)
- Require an empty remainder when splitting raw bytes into records. Return an error for a partial record. (`partial-byte-record`)
- Omit a plain default on an optional named TOML fixture field. Keep custom defaults and decoders. (`redundant-option-default`)
- derive a wire enum with named cases and update its readers and fixtures (`serde-bool-codec`)
- derive the wire enum with named cases and update its readers and fixtures to use those cases. Translate native packed bits at the hardware boundary. (`serde-bool-wire`)
- write a plain `#[serde(default)]` on each field that may be missing, and give the field a type whose `Default` is the missing value, such as `Option<T>`. A default hides an absence decision inside the derive, so it stays on the one field, where a reviewer can check that a missing value means that default and erases no state that needs `Option` or a variant of its own. (`serde-default`)
- Use a named wire type or fixed array with `try_from`, `from` or `into`. Rebuild a skipped index on every successful `try_from` path. Use `serde_big_array::BigArray` for long arrays. Keep `serialize_with` for optional fields and an empty `bound` when a generic family supplies the required bounds. (`serde-keys`)
- catch unknown tags with a plain `#[serde(other)]` on one unit variant, such as `Other`, of an enum with `#[serde(tag = "..")]`; keep an unknown payload as its own wire type. Unknown tags then become one explicit state; `other` keeps no payload, so a payload that matters gets a wire type of its own. (`serde-other`)
- derive `Deserialize` on a wire enum with the accepted labels and match its named cases (`serde-wire-enum`)
- Give each value one owner. Borrow it for a call or pass a key or index. Reserve Arc for values shared across threads. (`shared-owner`)
- Borrow shared slices in a view. Keep mutable access local to the operation. Store an array when the length is fixed at compile time and use `Box<[T]>` for an owned buffer of runtime length. (`slice`)
- Use a name, a field path or a constructor as the base of a struct update. Bind a computed branch to a name first. (`struct-update`)
- propagate the conversion error with `?`, mapping it to a domain error when needed. For an intentionally capped quantity, express the cap before conversion so the bound is explicit. (`try-from-fallback`)
- Count the receiver and tuple components recursively toward the six-input limit. Move related data and its operations to a named domain type. (`tuple-arguments`)
- Name the parts of owned tuples in stored data and local signatures. Keep borrowed pairs, library trait signatures, matching, iterator adapters and direct map entries. A test helper can return two or three named locals directly in an `Ok` tuple. Check duplicate keys before constructing a map. (`tuple-ours`)
- Keep standard and library bounds, blanket traits that group bounds and workspace traits with multiple implementations. A public struct may default to a named local type. Otherwise state the type explicitly. (`type-param`)
- Use `()` for a library contract, a failure-only `Result<(), E>` or a compile-time assertion. Give meaningful state in your own fields and type arguments a name. (`unit-type`)
- Name states stored in your own types and arguments. Use `()` for an empty match arm, a closure that discards its input or a library contract such as `Ok(())`. (`unit-value`)

## Errors

- move the fallible steps into a function that returns a `Result`, and apply `?` there (`construct-expr-try-block`)
- return a `Result` with an error of ours (`construct-type-never`)
- Propagate a Result error with `?` or handle it explicitly with a named failure. (`discarded-result-error`)
- give each variant, or an error struct, one `#[error("...")]` that says what failed, as in `#[error("reading {0}")]`. The message sits on the variant it describes, so each failure is a named variant that a binary or a UI can show. (`error-message`)
- Propagate the error with ?. For a required test fixture, use expect with context. For an optional file, handle ErrorKind::NotFound explicitly. (`file-read-error`)
- Preserve failures with `?` or collect into a Result. When searching among domain values, `filter_map` can skip conversions rejected by `TryFrom`. Keep integer conversion errors visible. (`iterator-result-loss`)
- open or read the file once and match the result, `Err(error) if error.kind() == ErrorKind::NotFound => ..` (`lbyl-isfile-before-open`)
- propagate the parse error with `?`, or match it and name the case, `Err(error) => Err(ConfigError::Port(error))` (`parse-and-fallback-exception`)
- Select fixture tests by target in the runner. Use a reasoned ignore only when the fixture job runs ignored tests. Read required inputs directly and report read or validation failures. For optional files, handle NotFound explicitly and propagate other errors. (`required-fixture`)
- propagate the error with `?`, or match the error variants that have a real fallback by name and propagate the rest, `Err(ReadError::Missing) => Ok(Config::default()), Err(other) => Err(other)` (`sentinel-fallback-function`)
- write a plain `#[source]` on the one field of a `thiserror::Error` struct or variant that holds its cause. The context names the failed operation while the cause keeps its type and source chain, and one cause per error keeps one chain. (`source-field`)
- name the type for the failure it reports, as in `LoadError`, or return it as a `Result`'s error, and give a struct named fields; a type that reports no failure derives no `thiserror::Error` (`thiserror-host`)

## Imports

- list the crate in `Cargo.toml` and import with `use` (`construct-item-extern-crate`)
- Import each name you use. A child test module can use `super::*`. (`construct-item-use-glob`)
- Import a name as written or qualify it through its module. Use `as _` to import trait methods without binding the trait name. (`construct-item-use-rename`)
- write the full path `std::iter::from_fn` at its one call, the receiver drain `std::iter::from_fn(|| receiver.try_recv().ok()).find_map(..)` (`receiver-import`)

## Collections

- build the sequence with an iterator adapter chain (`construct-expr-gen`)
- Use `get` for partial lookups. Rust checks the key type on `EnumMap<K, V>`, including generic and manually implemented keys. Check the range of a manual `Enum` implementation. Keep constant array indices within bounds. (`construct-expr-index`)
- build the sequence with an iterator adapter chain (`construct-expr-yield`)
- State the membership test directly with `items.iter().filter(is_eligible).count()`. If deriving the value can fail, handle the failure before counting. (`count`)
- match the lookup and handle `None` in its own arm, `match names.get(&id) { Some(name) => greet(name), None => Greeting::Anonymous }` (`dict-get-empty-string-default`)
- Derive an exhaustive traversal from the type or verify that every member occurs once. The compiler checks unit enum lists named `ALL` or `ALL_BY_…`. Test meaningful order independently. Keep intentional subsets and repeating schedules separate. (`exhaustive-traversal`)
- Carry the changing value through the fold and return the next value at every step. Use a loop for ordered actions. Use `last` when the final item itself is the answer. (`fold-accumulator`)
- Use an ordered collection or sort the complete sequence before selecting a position or performing ordered work. Keep hash lookups and membership tests when their order is immaterial. (`hash-order`)
- When every step matters, carry state and the last output together through a fold or use a loop. Preserve empty input and a final absent output. Taking only the last input skips earlier steps. (`map-last-state`)
- Reject excess authored input before bounded consumption. Read at most one extra element to detect overflow and use the checked constructor. Name deliberate truncation explicitly. (`model-bounded-truncation`)
- Consider returning impl Iterator. Check whether early exit or delayed evaluation would skip required work or change when it runs. (`model-collected-iterator`)
- Bound a repeating iterator before a search or use a type that guarantees termination. Test an absent match and wraparound. Keep bounded repetition and deliberate streams. (`model-cycle-search`)
- Derive each mapped value from the item and immutable inputs. Pass changing state explicitly to `fold` for a final value or `scan` for successive values. Keep ordered actions in a loop. (`model-iterator-state`)
- Review map fields read together with the same key. Group related settings in one record per key. Keep independent collections separate and check any change to serialized data. (`model-keyed-record`)
- When a key names one asset, resolve it through one checked lookup shared by validation and use. Reject missing, duplicate and unusable declarations. Test both duplicate orders. Keep priority explicit when several rows may qualify. (`model-lookup-agreement`)
- Check combined run lengths against the destination before writing. Account for every gap and retained region. Reject overflow, excess and shortfall. Preserve deliberate best-effort writes. (`model-run-extent`)
- Test both sides of each threshold, including equality and the final fallback. Use expected results independent of the table. (`model-threshold-boundaries`)
- Drain a channel with `std::iter::from_fn(|| receiver.try_recv().ok()).find_map(...)` when disconnection and an empty channel have the same meaning. Use `from_fn` freely for other pull sources. (`receiver-drain`)
- call it in place as the receiver drain `std::iter::from_fn(|| receiver.try_recv().ok()).find_map(..)`. Called in place, its source, end and consumer stand in one expression the iterator can't escape. (`receiver-value`)
- Repeat a literal, path or constant, as in `[None; N]` or `[Colour::BLACK; N]`. Bind an intentional single computation first. Use `std::array::from_fn` to compute each element separately. (`repeat`)
- build the collection in one expression, `BTreeSet::from([first, second])` or `rows.iter().map(|row| (row.key, row.value)).collect()`; for a fixed set of keys, declare a struct with a field per key (`repeated-dict-key-assignment`)
- Use `any` for `||` and `all` for `&&` over like items. Keep work lazy and in order with `keys.iter().map(load).any(is_expired)`. Keep direct method calls when the compiler proves they test different named types. An array of calls evaluates every call up front. (`repeated-function-or-chain`)
- Order first-match integer thresholds strictly. Increase upper bounds and decrease lower bounds. Preserve intentional overlaps in general priority tables. (`threshold-order`)
- map each item to its result with one `match` and collect from an iterator over the input, `source.chars().map(Token::of).collect()`; the iterator keeps the position, and `enumerate` gives it where a result needs it (`tokenizer-char-append-branch`)
- iterate the iterator itself, `for entry in entries.iter().filter(..)`; when the loop changes the collection it reads, write the change as one call such as `retain` (`unnecessary-list-call`)
- declare a struct with an `Option` field per key and fill it in one literal, `Fields { name, port }`; a map built from items comes from one `collect`, `rows.iter().map(|row| (row.key, row.value)).collect()` (`update-if-present-dict`)
- Keep insertion loops inside `Extend::extend` and `FromIterator::from_iter` and loops that check the destination before pushing each first occurrence. Use `filter`, `map` and `collect` for independent items. Use `extend` when the order, duplicate policy and updates before failure agree. (`verbose-dict-update`)
- Check the lengths before pairing or take matching slices. Use zip for equal arrays, optional pairs, counters, comparisons, destination slots, bounded cursor reads or an endless input. Check which items survive truncation and whether the counter can overflow. (`zip-pairs-by-position`)

## Text

- parse into the type you need and match the `Result`; the parser checks the whole format, the `.` test only one character of it (`manual-float-dot-check`)
- match `strip_prefix` or `strip_suffix`, `match line.strip_prefix(MARK) { Some(rest) => rest, None => line }` (`manual-removeprefix-replace`)
- keep the relative path a `Path` from `strip_prefix`, and join its `components()` with `/` where text is needed (`oswalk-relpath-sep-replace`)
- test only `text.trim().is_empty()` (`redundant-blank-check`)
- Keep literal labels in slices, vectors, named errors and tables. Preserve library signatures. Borrow runtime text from the caller and give each failure a named variant. (`static-str`)
- write one `format!`, `format!("{host}{port}")` (`verbose-string-concat-str`)
- write one `format!` with the literal as its template, `format!("port {port}")` (`verbose-string-literal-plus-str`)
- convert the value directly, `u64::from(count)` or `u64::try_from(count)`, or parse the original text once with `parse` (`verbose-type-conversion-chain`)
- call `is_match` where the check is made, or give the type a constructor that parses the text once into a checked value (`wrapper-isvalid-oneliner`)

## Tests

- assert inequality with `assert_ne!(a, b)`, which shows both values when it fails (`assert-comparison`)
- make each test pass on its first run: pass in the clock, the seed and the ordering it depends on, and wait on events, not on time (`flaky`)
- Require a nonempty collection at decode when a suite promises cases. Check empty input and a wrong answer independently. An individual case may expect no effects. (`model-test-sequence`)
- Use a proptest strategy, fixed data, or a controlled clock. (`nondeterministic-test-input`)
- Use the shared proptest profile and a strategy per core type. Test shell behavior with examples at its seam and replay counterexamples as explicit test cases. (`proptest-profile-override`)
- call the function under test from the test; only a test file declared in `[[e2e]]` in checks.toml starts the binary, at most 8 times (`starts-own-program`)
- write a bare `#[tokio::test]` on an `async fn`, and test a plain fn with `#[test]` (`tokio-test`)

## Modules

- put the platform code in a `fn`, `impl`, `use` or `mod` of its own under the `cfg`, with its counterpart under the other predicate; a whole file takes `#![cfg]` as its first line. `cfg` is a compile-time branch; at item level each platform's code reads as a whole item, next to its counterpart. (`cfg-host`)
- pair each `cfg` `fn`, `impl` and `use` with one under the other predicate in the same file, `#[cfg(unix)] fn socket` with `#[cfg(not(unix))] fn socket`, so every target builds the same names. `cfg` is a compile-time branch; in pairs, both sides stand next to each other and every target has the same names. (`cfg-pair`)
- Use `cfg` for tests, doctests and platform APIs. Gate target-specific items at compile time. Keep application choices in data. (`cfg-predicate`)
- Use `#[default]` on the default enum variant and `#[should_panic]` on a panic test. Share fixture modules with `#[path]`. Use `#[track_caller]` for assertion helpers and plain `#[inline]` for a hint. Give ignored fixture tests a reason. Keep lint settings strict. (`construct-attribute`)
- call a Rust crate that wraps the foreign code (`construct-item-foreign-mod`)
- read only `CARGO_PKG_*` and `CARGO_MANIFEST_DIR` at build time; take any other setting from the program's configuration or arguments when it runs. Cargo sets these at build time, so a missing one fails the build instead of the run; any other variable is read when the program runs, with `std::env::var`, which returns a `Result`. (`env`)
- embed the file once as `const NAME: &str = include_str!("file");` and read it through `NAME`. One constant then names the embedded input, with no file read at run time, and Cargo rebuilds the crate when the file changes. (`include-str`)
- Keep fields private when their struct is private. Check whether a macro uses field visibility to generate an external interface before removing it. Record an imposed interface under the existing `third-party-shape` allowance. (`pub-field-private-struct`)
- make an item `pub` only when code outside its crate, other than tests, uses it, and narrow the rest to `pub(crate)` or less (`unused-public`)
- write `pub(crate)` for restrictions that resolve to the crate root. Keep narrower `pub(super)` or `pub(in ..)` restrictions so sharing stays within the chosen module. (`vis-crate`)

## In core modules

These rules apply only to core modules.

### Types

- take and return plain data in a core library's public API, with only the standard traits for comparing, converting, formatting and hashing as bounds, and keep traits, closures and futures in the shell. For a pure operation a reviewed `receiver-owned-trait` exception names the receiving crate, the production implementation in another crate and the dependency it keeps out (`api`)
- keep a recursive type's parts in a `Vec` and refer to them by index, in place of `Box`, `Rc` or `Arc` (`box`)

### Layers

- take and return data in the core, and await in the shell (`core-no-async`)

### Modules

- start a core library's root with `#![no_std]`, put `#[cfg(test)]` on the line before any `extern crate std`, and do the I/O in the shell (`core`)

## The clippy profile

- Clippy sets the `all`, `pedantic`, `nursery`, `cargo` groups to deny.
- Clippy sets `unwrap_used`, `expect_used`, `panic`, `todo`, `unimplemented`, `dbg_macro`, `disallowed_types`, `disallowed_macros`, `disallowed_methods`, `allow_attributes`, `allow_attributes_without_reason`, `undocumented_unsafe_blocks`, `shadow_reuse`, `shadow_same`, `shadow_unrelated`, `wildcard_enum_match_arm`, `unused_result_ok`, `excessive_nesting`, `print_stdout`, `print_stderr`, `exit` to deny.
- Clippy sets `redundant_pub_crate`, `manual_let_else`, `option_if_let_else`, `map_unwrap_or`, `single_match_else`, `missing_errors_doc`, `missing_panics_doc`, `must_use_candidate` to allow.
- `warn-on-all-wildcard-imports` is `true`.
- `excessive-nesting-threshold` is `3`.
- `too-many-arguments-threshold` is `6`.
- `max-struct-bools` is `0`.
- `max-fn-params-bools` is `0`.
- Not `hashbrown::DefaultHashBuilder`: hashes in a nondeterministic order; fix: use alloc::collections::BTreeMap or BTreeSet.
- Not `core::cell::Cell`, `core::cell::RefCell`, `core::cell::OnceCell`, `core::cell::LazyCell`, `core::cell::UnsafeCell`, `core::sync::atomic::AtomicBool`, `core::sync::atomic::AtomicI8`, `core::sync::atomic::AtomicI16`, `core::sync::atomic::AtomicI32`, `core::sync::atomic::AtomicI64`, `core::sync::atomic::AtomicIsize`, `core::sync::atomic::AtomicU8`, `core::sync::atomic::AtomicU16`, `core::sync::atomic::AtomicU32`, `core::sync::atomic::AtomicU64`, `core::sync::atomic::AtomicUsize`, `core::sync::atomic::AtomicPtr`, `std::sync::Mutex`, `std::sync::RwLock`, `std::sync::OnceLock`, `std::sync::LazyLock`, `tokio::sync::Mutex`, `tokio::sync::RwLock`, `tokio::sync::OnceCell`, `parking_lot::Mutex`, `parking_lot::RwLock`, `std::sync::Condvar`: holds mutable shared state; fix: return a new value instead.
- Not `hashbrown::HashMap`: iterates in hash order; fix: use alloc::collections::BTreeMap.
- Not `hashbrown::HashSet`: iterates in hash order; fix: use alloc::collections::BTreeSet.
- Not `bytes::Buf`: reads advance the buffer, so a result depends on evaluation order; fix: split the bytes with `split_at_checked` and match the parts.
- Not `serde_json::Value`, `serde_json::Map`, `serde_json::value::RawValue`, `serde_yaml::Value`, `serde_yaml::Mapping`, `serde_yaml_ng::Value`, `serde_yaml_ng::Mapping`, `serde_yml::Value`, `serde_yml::Mapping`, `toml::Value`, `toml::Table`, `serde_value::Value`, `rmpv::Value`, `rmpv::ValueRef`, `serde_cbor::Value`, `ciborium::value::Value`: represents untyped data; fix: define a type for the payload.
- Not `serde_json::to_value`, `serde_json::from_value`, `serde_yaml::to_value`, `serde_yaml::from_value`, `serde_yaml_ng::to_value`, `serde_yaml_ng::from_value`, `serde_yml::to_value`, `serde_yml::from_value`, `serde_value::to_value`, `serde_cbor::value::to_value`, `serde_cbor::value::from_value`: converts through untyped data; fix: serialize or deserialize a declared type directly.
- Not `bool::then`, `bool::then_some`: hides a choice in a call; fix: write a `match` or an `if`.
- Not `str::split_at`: panics past the end or off a char boundary; fix: use `split_at_checked` and match the result.
- Not `slice::split_at`: panics past the end; fix: use `split_at_checked` and match the result.
- Not `slice::split_at_mut`: panics past the end; fix: use `split_at_mut_checked` and match the result.
- Not `bytes::Buf::get_u8`, `bytes::Buf::get_i8`, `bytes::Buf::get_u16`, `bytes::Buf::get_u16_le`, `bytes::Buf::get_u16_ne`, `bytes::Buf::get_i16`, `bytes::Buf::get_i16_le`, `bytes::Buf::get_i16_ne`, `bytes::Buf::get_u32`, `bytes::Buf::get_u32_le`, `bytes::Buf::get_u32_ne`, `bytes::Buf::get_i32`, `bytes::Buf::get_i32_le`, `bytes::Buf::get_i32_ne`, `bytes::Buf::get_u64`, `bytes::Buf::get_u64_le`, `bytes::Buf::get_u64_ne`, `bytes::Buf::get_i64`, `bytes::Buf::get_i64_le`, `bytes::Buf::get_i64_ne`, `bytes::Buf::get_u128`, `bytes::Buf::get_u128_le`, `bytes::Buf::get_u128_ne`, `bytes::Buf::get_i128`, `bytes::Buf::get_i128_le`, `bytes::Buf::get_i128_ne`, `bytes::Buf::get_uint`, `bytes::Buf::get_uint_le`, `bytes::Buf::get_uint_ne`, `bytes::Buf::get_int`, `bytes::Buf::get_int_le`, `bytes::Buf::get_int_ne`, `bytes::Buf::get_f32`, `bytes::Buf::get_f32_le`, `bytes::Buf::get_f32_ne`, `bytes::Buf::get_f64`, `bytes::Buf::get_f64_le`, `bytes::Buf::get_f64_ne`: reads advance the buffer, so a result depends on evaluation order; fix: split the bytes with `split_at_checked` and match the parts.
- Not `core::iter::Iterator::for_each`, `core::iter::Iterator::try_for_each`: runs an effect per item in a closure; fix: write a `for` loop.
- Not `serde_json::json`: builds untyped JSON; fix: serialize a declared type.
