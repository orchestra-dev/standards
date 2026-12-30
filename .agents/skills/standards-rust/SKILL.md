---
name: standards-rust
description: The standards' rules for Rust code. Use whenever you write or edit Rust code.
---

# The Rust standards

`checks skills` writes this file from the rules the project enables; change a rule, then rerun it. Each rule's failing and passing example is in [examples.md](examples.md).

## Naming

- name the states in an enum and use the case directly, such as `MiniMapTurn::Runs`. For a condition that is known at compile time, use a predicate such as `const fn has_values() -> bool { RANGE.is_some() }`. (`bool-literal`)
- name the value in a `const` item (`construct-expr-const-block`)
- Name the value or use `let _ =` for an unused infallible result. Propagate errors first, as in `let _ = save()?;`. (`construct-expr-infer`)
- discard a value with `let _ = value;`; keep `drop` for a named value whose resource it releases early, as in `drop(guard);`. `let _ =` is then the one discard idiom, and `drop` keeps one meaning: releasing a held resource early. (`drop-discard`)
- discard a value with `let _ = value;`. `let _ =` is then the one discard idiom, and `drop` keeps one meaning: releasing a held resource early. (`drop-fn`)
- name the one thing it holds or does in at most 3 words, `retry_delay` or `RetryDelay`; split a name joined by `and` or `or` into one definition per part (`name-words`)
- Start a query with `is_`, `has_`, `can_` or `should_` and borrow inputs immutably. For a state change, name the operation and its outcome. Preserve which calls run and in what order. (`predicate-name`)

## Immutability

- keep the array immutable: bind it with `let`, pass it by value or by `&`, and build a changed copy with `map` instead of writing into it. An immutable array keeps its count a fact the compiler checks, and a changed value flows forward as a new array. (`array-value`)
- Bind a derived value to a new name. Give a state change a named method on the type that owns it. Keep related writes together in that method so callers can see which transition they request and what can fail. (`assign-field`)
- write a `const` (`construct-item-static`)
- write a `const`, and pass changing state as a value (`construct-item-static-mut`)
- bind the whole value by name, `number @ 3`, and pass it on instead of changing it. An immutable binding keeps the matched value whole, so the arm passes it on without rebuilding or cloning it. (`ident-at`)
- Describe a new collection with a literal or an iterator ending in `collect`. Use `format!` for a string. For a sequence of decisions, name the state and its transition. Preserve the first error and the policy for duplicate keys. (`let-mut`)
- match a shared reference, `&pat`, or bind by value; to change state, call a `&mut self` method on its owner. A shared borrow keeps the match read-only, so a value changes only through its owner's methods. (`shared-pattern`)
- Keep a single live owner. A type that the compiler proves implements Copy can also derive Clone. A reviewed `transactional-copy` exception must name the private candidate, the commit after success and a failure test that compares every carried value. (`state-clone`)

## Control flow

- Use a condition, a guard or a direct predicate answer. Preserve the order and skipped evaluations of `&&` and `||`. Give a choice that travels a named type. The compiler distinguishes primitive integer complement from Boolean negation. (`bool-bound`)
- end the actor `loop` with `break value`, its outcome; to run until the input ends, iterate it with `for item in list { .. }` or an adapter chain. The loop's outcome is then a value its caller can match, and every other iteration stays a `for` or an adapter chain. (`break`)
- Pass a literal, constant or path to `unwrap_or`. A record initializer can keep its own field with `aim: aim.unwrap_or(previous.aim)` when Rust proves a direct `Copy` read from an immutable local of the same record type. Use a match to compute a fallback only on absence. (`choose-default`)
- For a fixed destination, select the value and write once, as in `self.mode = if ready.is_set() { Mode::Run } else { Mode::Wait };`. Preserve the order of the condition, receiver, key and value. Name separate steps when any of them has effects. (`conditional-same-target-subscript-assign`)
- Use one `match` for mutually exclusive cases of a stable value. When both actions can run, name the independent predicates and preserve their order. Check whether the first action changes the second decision. (`consecutive-if-same-variable`)
- move the block into a function and leave it with its value, or branch with `match` (`construct-expr-block-labeled`)
- skip the item in the iterator, with `filter` or `filter_map` (`construct-expr-continue`)
- write a `match` with an arm per case; an `if let` with no `else` stays allowed. The number of branches then decides between `if let` and `match`, not taste, so a two-way decision is always a `match` with every arm written out. (`construct-expr-if-let`)
- end with the value, propagate with `?`, or use `let PATTERN = value else { return fallback; };` (`construct-expr-return`)
- iterate with an adapter chain or a `for` over an iterator (`construct-expr-while`)
- iterate with an adapter chain or a `for` over an iterator (`construct-expr-while-let`)
- name the value in a `const` item and match on the constant (`construct-pat-const`)
- match on a reference, `match &value`, and bind the name plainly (`construct-pat-ident-ref`)
- match on an enum of ours that names the two states (`construct-pat-lit-bool`)
- use a single `return value` for a guard and a `match` for other branches (`construct-stmt-let-else`)
- bind the value where it is computed, `let name = value;` (`construct-stmt-let-uninit`)
- then_some evaluates its argument even for rejected items. Check side effects, moves and borrowing before splitting. (`filter-map-selection`)
- match the lookup itself, `match index.get(&key) { Some(entry) => use_entry(entry), None => miss(key) }`; when only presence matters, test `index.contains_key(&key)` (`get-then-none-check`)
- build the guard from comparisons (`==`, `!=`, `<`, `<=`, `>`, `>=`) and `matches!`, joined by `&&`, `||` and `!`; move any other condition into an `if` inside the arm (`guard`)
- test the condition in an `if` around the `match` or inside the arm, or bind the value it tests in the pattern, `Some(seq) if seq > last`. The guard then sits on the arm it selects and reads the value that arm matched. (`guard-bound`)
- Name what happens when the guard fails. Repeat the pattern or match the outer cases and decide inside each arm. For a local enum, a guard binding one scalar or fieldless `Copy` value can fall through to `Variant(_)`. Group only guarded variants that share the same outcome. Keep absence distinct from rejection. Use a catchall only when the same policy should cover future cases. (`guard-fallback`)
- write an `if cond { a } else { b }`, or a `match` on the value whose patterns name its cases (`guard-only`)
- Match literal values directly, as in `Some(0)`. Use a range pattern for an integer or character bound. For an ordered type such as Duration, compare the bound value inside the arm. (`guard-pattern`)
- write a `match` with one arm per outcome; an `if` keeps two branches, `if cond { a } else { b }` (`if-chain`)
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
- write a `match` with an arm per variant, `match name { Some(name) => Label::Named(name), None => Label::Anonymous }`; the arm binds the value the condition only tested (`ternary-none-comparison`)
- bind the chosen value once, `let port = given.unwrap_or(Port::DEFAULT)`, or write a `match` whose `None` arm computes the default (`verbose-none-default`)

## Functions

- write the work as an `async fn` and await its call, or run it alongside with `tokio::spawn(async move { .. })`. An `async fn` keeps async work visible as a named function whose signature says it waits, so spawned work is either an awaited call or a block handed to `tokio::spawn`. (`async-block`)
- bind the closure with `let row = |value| ..;` and only call it, as `row(value)`, or pass it to an adapter such as `map`; write a named fn for anything stored, returned or captured, and pass that fn to a library call that takes a closure, as `register(on_open)`. A local closure keeps a helper and all its uses in one block; a shape shared across functions stays a named fn, since copying it into each caller grew the code when measured. (`closure`)
- Use one expression for a direct projection or predicate. Give a multi-step decision a name and pass that function. For ordered actions write a loop that shows when each action runs and how it can fail. (`closure-block`)
- pass closures only to the std adapters such as `map`, `filter`, `and_then` and `retain`; give a library method that takes a closure a named fn of ours, as `link.update(set_state)` (`closure-method`)
- annotate only a plain immutable parameter of a closure bound by `let`, as in `let row = |value: &str| ..`; otherwise drop the annotation, or write a named fn (`closure-param`)
- write the work as an `async fn` and pass it by name, as `map(fetch)` (`construct-expr-closure-async`)
- write a plain closure (`construct-expr-closure-static`)
- call a safe API that does the same (`construct-expr-unsafe`)
- drop the `extern` and its ABI string (`construct-item-fn-extern`)
- write `self`, `&self` or `&mut self` (`construct-item-fn-receiver-typed`)
- write the function without `unsafe` (`construct-item-fn-unsafe`)
- take a slice of the values (`construct-item-fn-variadic`)
- write a function (`construct-item-macro-rules`)
- Call a function and report failures with `Result`. In tests, use the standard `assert_eq!` or `assert_ne!` to show both values. Rename any conflicting macro or import. (`construct-macro`)
- split it into named steps, or make it a dispatcher, one `match` or `select!` whose arms are each one expression or call; move a table literal into a `const` (`fn-lines`)
- split it into two methods, one that reads the value from `self` and one that takes it as a plain parameter, so each caller says which it means (`optional-param-self-getter-fallback`)
- put `#[tokio::main]` only on the binary's `async fn main`, and call the other fn from it (`tokio-main`)

## Types

- write the length as an integer literal, `[u8; 32]`, or name it as a constant, `[Provider; COUNT]`. A length in the type makes the count a compiler check, as `[Duration; 4]` does for a four-step schedule; a list whose length is incidental stays a `const` slice, `&[T]`, so no one counts it by hand. (`array-type`)
- name the states in an enum and use its cases directly. Use a scalar predicate result for an immediate decision, such as `const fn has_values() -> bool`. When the choice is persisted, use the named cases on the wire and update its readers and fixtures. (`bool-position`)
- Store the keys for membership or represent retained cases with a named enum. (`bool-storage`)
- pass the bounded value directly. Validate when converting a raw number or narrowing to a different range. (`bounded-value-recheck`)
- enforce the variant's range in its payload type or validate a private representation on every construction path. Test construction and deserialization at the last accepted and first rejected values (`checked-variant`)
- Expose slices so callers can replace elements while the owner preserves its checked length. (`checked-vector-escape`)
- Use `Result<(), E>` for a fallible action and propagate its error with `?`. Name ordinary outcomes in an enum. Use `bool` for a read-only question such as `is_empty`. (`choose-unit`)
- Serialize the vector newtype directly. Keep the fallible conversion on decode. (`cloned-wire-vector`)
- Reject invalid authored quantities during constant evaluation. Pass checked values to constructors. Apply a specified default or saturation explicitly when reading the input. (`constant-fallback`)
- derive only those traits, and write any other behaviour as a function of ours (`construct-derive`)
- Use `From` or `TryFrom`. A publicly reachable const helper can widen its single integer argument directly when the conversion is lossless on every target. Local macro expansions follow the same rule. Derive range sizes from the bounded type’s `COUNT`. (`construct-expr-cast`)
- call the item through its type or trait path, `Type::item` or `Trait::item` (`construct-expr-path-qualified`)
- borrow with `&` or `&mut` (`construct-expr-raw-addr`)
- copy with a method such as `copied` or `cloned`, or bind the value with a `&` pattern (`construct-expr-unary-deref`)
- write the concrete type, such as `std::vec::IntoIter<Row>` where `impl Iterator<Item = Row>` stood (`construct-generics-assoc-binding`)
- pass an integer dimension or checked bound by name or literal. Pass ordinary choices as runtime arguments (`construct-generics-const-arg`)
- use const parameters for dimensions, capacities and checked ranges. Pass tuning values as function arguments (`construct-generics-const-param`)
- call the named fn of ours directly in place of the parameter the bound constrains, and pass it owned values (`construct-generics-hrtb`)
- take the concrete type in place of the bounded parameter, `fn show(value: Code)`, so no bound is needed (`construct-generics-where`)
- drop the `= value` and map the variant to its value in a `match` (`construct-item-enum-discriminant`)
- implement a trait without associated types, or write the methods on an inherent impl (`construct-item-impl-type`)
- implement only traits that are safe to implement (`construct-item-impl-unsafe`)
- name the fields in a struct with named fields; a struct of one unnamed field, a newtype, stays allowed (`construct-item-struct-tuple`)
- make it a variant of an enum of ours, or a struct with named fields (`construct-item-struct-unit`)
- write the behaviour as functions over an enum of ours, which a `match` dispatches. A reviewed `receiver-owned-trait` exception names the pure operation the receiving crate needs, its production implementation in another crate and the dependency an enum would introduce. Keep host operations in the shell. (`construct-item-trait`)
- write the type out, or wrap it in a newtype of ours (`construct-item-type`)
- write an enum with a variant per case (`construct-item-union`)
- name the cases in an enum of ours and dispatch them with a `match` (`construct-type-fn-ptr`)
- return the concrete type (`construct-type-impl-trait-ret`)
- write the type out (`construct-type-infer`)
- name the concrete type (`construct-type-path-qualified`)
- use a reference, `&T` or `&mut T` (`construct-type-ptr`)
- Write `+` and `-` for total operations on concrete local domain values. Configure exact ordered Clippy operand pairs and keep other arithmetic explicit. (`domain-arithmetic`)
- Deserialize the domain enum directly when both mappings preserve every variant and its wire name. (`duplicate-fixture-enum`)
- name the cases in an enum of ours and match on it, or take the one concrete type (`dyn`)
- read `self.0` only in the newtype's own `impl`, and give callers a method or a whole-value operation, `a.cmp(&b)` for `a.0.cmp(&b.0)`; give a tuple's parts names in a struct. Reaching into `.0` stops callers using the newtype as a whole value, and a derived order on a one-field newtype is already the order of its field. (`field-position`)
- Collect checked conversions into a Result and propagate the failure before using the sequence. (`filter-map-conversion`)
- Prefer an inherent method or a free function. Derive serialization and error traits. Standard Add and Sub can express total operations on concrete local domain operands. For a reviewed `receiver-owned-trait` exception, name the receiving crate, production implementation and dependency it keeps out. Test doubles alone do not qualify. (`impl-trait`)
- take a concrete type, or an enum of ours whose variants name the cases, and match on it. A reviewed `receiver-owned-trait` exception for a pure operation must cover its declaration, implementations and bounds. (`impl-trait-arg`)
- Use the bounded type directly for interchangeable values. Give distinct roles their own newtypes over the shared bounded type. Enforce the same range during construction and decoding. (`integer-wrapper-range`)
- let Rust infer the lifetime, as in `impl Decoder<'_>`, omit it where possible, or own the value. A trait impl writes the lifetimes its trait requires (`lifetime`)
- take owned values, or borrow only for the length of a call with elided lifetimes, `fn first(name: &str) -> Name`; a trait impl declares the lifetimes its trait demands (`lifetime-param`)
- Choose the active configuration at the boundary. Use it for admission, restoration and the next operation on the same state. Exercise a contrasting configuration and keep independent variants selectable. (`model-configuration-source`)
- Validate executable data for each role at construction and decode. Use checked types for distinct guarantees such as a finite sequence and a loop. Check empty programs, endings and jump targets. Share the interpreter. (`model-program-roles`)
- Derive redundant progress from the authoritative position or check agreement when restoring against the current program. Preserve saturation and wraparound. Test the next step and keep independent clocks separate. (`model-restored-progress`)
- When variants share a payload and processing steps, carry their distinction in a named mode field. Keep separate cases when their invariants or operations differ. (`model-shared-payload`)
- When states share a progression, define the next step on the sequence type. Let each enclosing state decide what completion means. Preserve distinct paths that skip or reverse steps. (`model-shared-progression`)
- When a transition fixes both a destination and a one-time effect, name the transition and construct both together. Keep independently variable effects separate. (`model-transition`)
- Bound the counter or enumerate and convert each index with a checked conversion. (`narrow-zip-counter`)
- Store and encode the named cases of a choice in data fields. (`numeric-choice`)
- give each alternative an enum variant, including the empty case when meaningful. Validate separate wire fields when decoding external data. (`optional-fields-exclusive`)
- group the required fields in a struct and make the whole value optional. Validate separate wire fields when decoding external data. (`optional-fields-together`)
- Derive order on a newtype, a named record with fields in priority order, or a unit enum used for deterministic storage. The record or enum must be a key of a standard BTreeMap or BTreeSet. Give business priority an explicit comparison or ordered list. Keep numeric identities independent of declaration order. (`ord-host`)
- Require an empty remainder when splitting raw bytes into records. Return an error for a partial record. (`partial-byte-record`)
- Omit a plain default on an optional named TOML fixture field. Keep custom defaults and decoders. (`redundant-option-default`)
- derive a wire enum with named cases and update its readers and fixtures (`serde-bool-codec`)
- derive the wire enum with named cases and update its readers and fixtures to use those cases. Translate native packed bits at the hardware boundary. (`serde-bool-wire`)
- write a plain `#[serde(default)]` on each field that may be missing, and give the field a type whose `Default` is the missing value, such as `Option<T>`. A default hides an absence decision inside the derive, so it stays on the one field, where a reviewer can check that a missing value means that default and erases no state that needs `Option` or a variant of its own. (`serde-default`)
- Use the shared wire attributes. A standalone `try_from` can delegate to an explicit checked conversion into private state. A private lookup index may use `skip` when the decoder rebuilds it from the input on every successful path. Keep unrelated mapping logic beside the wire type. (`serde-keys`)
- catch unknown tags with a plain `#[serde(other)]` on one unit variant, such as `Other`, of an enum with `#[serde(tag = "..")]`; keep an unknown payload as its own wire type. Unknown tags then become one explicit state; `other` keeps no payload, so a payload that matters gets a wire type of its own. (`serde-other`)
- derive `Deserialize` on a wire enum with the accepted labels and match its named cases (`serde-wire-enum`)
- keep `&[T]` to a parameter, a `const` or a shared returned view such as `Option<&[T]>`; store a `Vec<T>`, or an array `[T; N]` when the count matters. A shared slice is read-only, and returning a view of the input or of `self` needs no copy. (`slice`)
- bind the base to a name first and write `..base`, or build it with a constructor call such as `..Options::new()` or a method call such as `..outbox.current()`. A named base or a call shows where the remaining fields come from, so `..base` reads as this value with these fields changed, which is how a value changes without a mutable binding. (`struct-update`)
- propagate the conversion error with `?`, mapping it to a domain error when needed. For an intentionally capped quantity, express the cap before conversion so the bound is explicit. (`try-from-fallback`)
- Count tuple components recursively. Move related data and its operations to a named domain type. (`tuple-arguments`)
- Name stored data with a struct or newtype. Keep tuples for match subjects and immediately destructured test rows. A pair can feed a standard map directly through iterator map and collect. For BTreeMap::from, use a literal array of distinct unit variants of one enum with derived equality and order, each paired with a named, non-generic value type. Check dynamic input for duplicate keys before collecting. (`tuple-ours`)
- write the parameter bare, `struct Tagged<T> { value: T }`, and take a concrete type wherever the code calls a trait method on it; a trait impl writes what its trait's signature demands. An unbounded parameter keeps distinct types apart, such as two kinds of provider id, without converting them to text, and its signature needs no trait search to show what the code does with them. For a reviewed `receiver-owned-trait` exception use the same reason on the declaration, implementations and bounds. (`type-param`)
- drop the type, return nothing or `Result<(), E>`, or name the state in a type of ours; `()` stays only as a type argument of a type this file doesn't declare, such as `oneshot::Sender<()>`, or as `fn main`'s return type. `()` carries no state to name, so our own types don't hold it; `Result<(), E>` is std's failure-only result, and `?` works through it. (`unit-type`)
- end the fn with no return value, or name the state in a type of ours; `()` stays only as an argument of a fn, method or variant this file doesn't declare, such as `Ok(())` or `tx.send(())`, or as a field of a struct it doesn't declare. Where a library's signature asks for `()`, the call explains the shape where it stands; past that edge our own items name what they hold. (`unit-value`)

## Errors

- move the fallible steps into a function that returns a `Result`, and apply `?` there (`construct-expr-try-block`)
- return a `Result` with an error of ours (`construct-type-never`)
- Propagate a Result error with `?` or handle it explicitly with a named failure. (`discarded-result-error`)
- give each variant, or an error struct, one `#[error("...")]` that says what failed, as in `#[error("reading {0}")]`. The message sits on the variant it describes, so each failure is a named variant that a binary or a UI can show. (`error-message`)
- Propagate the error with ?. For a required test fixture, use expect with context. For an optional file, handle ErrorKind::NotFound explicitly. (`file-read-error`)
- Keep failure distinct from absence. Collect into a Result, propagate each error with `?` or explicitly match the errors a search may skip. Stop at the first match or error in input order. (`iterator-result-loss`)
- open or read the file once and match the result, `Err(error) if error.kind() == ErrorKind::NotFound => ..` (`lbyl-isfile-before-open`)
- propagate the parse error with `?`, or match it and name the case, `Err(error) => Err(ConfigError::Port(error))` (`parse-and-fallback-exception`)
- Select fixture tests by target in the runner. Use a reasoned ignore only when the fixture job runs ignored tests. Read required inputs directly and report read or validation failures. For optional files, handle NotFound explicitly and propagate other errors. (`required-fixture`)
- propagate the error with `?`, or match the error variants that have a real fallback by name and propagate the rest, `Err(ReadError::Missing) => Ok(Config::default()), Err(other) => Err(other)` (`sentinel-fallback-function`)
- write a plain `#[source]` on the one field of a `thiserror::Error` struct or variant that holds its cause. The context names the failed operation while the cause keeps its type and source chain, and one cause per error keeps one chain. (`source-field`)
- name the type for the failure it reports, as in `LoadError`, or return it as a `Result`'s error, and give a struct named fields; a type that reports no failure derives no `thiserror::Error` (`thiserror-host`)

## Imports

- list the crate in `Cargo.toml` and import with `use` (`construct-item-extern-crate`)
- import each name the file uses (`construct-item-use-glob`)
- import the name as it is, or name it by its module path, `module::Name` (`construct-item-use-rename`)
- write the full path `std::iter::from_fn` at its one call, the receiver drain `std::iter::from_fn(|| receiver.try_recv().ok()).find_map(..)` (`receiver-import`)

## Collections

- build the sequence with an iterator adapter chain (`construct-expr-gen`)
- Use `get` for partial lookups. The compiler recognizes in-range array literals and named constants. An EnumMap key can use u8, bool or a derived Enum whose fields also have total key types. (`construct-expr-index`)
- build the sequence with an iterator adapter chain (`construct-expr-yield`)
- State the membership test directly with `items.iter().filter(is_eligible).count()`. If deriving the value can fail, handle the failure before counting. (`count`)
- match the lookup and handle `None` in its own arm, `match names.get(&id) { Some(name) => greet(name), None => Greeting::Anonymous }` (`dict-get-empty-string-default`)
- Derive an exhaustive traversal from the type or verify that every member occurs once. The compiler checks unit enum lists named `ALL` or `ALL_BY_…`. Test meaningful order independently. Keep intentional subsets and repeating schedules separate. (`exhaustive-traversal`)
- Carry the changing value through the fold and return the next value at every step. Use a loop for ordered actions. Use `last` when the final item itself is the answer. (`fold-accumulator`)
- Use an ordered collection or sort the complete sequence before selecting a position or performing ordered work. Keep hash lookups and membership tests when their order is immaterial. (`hash-order`)
- When every step matters, carry state and the last output together through a fold or use a loop. Preserve empty input and a final absent output. Taking only the last input skips earlier steps. (`map-last-state`)
- Reject excess authored input before bounded consumption. Read at most one extra element to detect overflow and use the checked constructor. Name deliberate truncation explicitly. (`model-bounded-truncation`)
- Bound a repeating iterator before a search or use a type that guarantees termination. Test an absent match and wraparound. Keep bounded repetition and deliberate streams. (`model-cycle-search`)
- Derive each mapped value from the item and immutable inputs. Pass changing state explicitly to `fold` for a final value or `scan` for successive values. Keep ordered actions in a loop. (`model-iterator-state`)
- Review map fields read together with the same key. Group related settings in one record per key. Keep independent collections separate and check any change to serialized data. (`model-keyed-record`)
- When a key names one asset, resolve it through one checked lookup shared by validation and use. Reject missing, duplicate and unusable declarations. Test both duplicate orders. Keep priority explicit when several rows may qualify. (`model-lookup-agreement`)
- Check combined run lengths against the destination before writing. Account for every gap and retained region. Reject overflow, excess and shortfall. Preserve deliberate best-effort writes. (`model-run-extent`)
- Test both sides of each threshold, including equality and the final fallback. Use expected results independent of the table. (`model-threshold-boundaries`)
- drain a receiver with `std::iter::from_fn(|| receiver.try_recv().ok()).find_map(|event| ..)`, pulling inline and consuming at once; build any other iterator from a list with adapters. Source, end and consumer then stand in one expression the iterator can't escape; a source that is really awaited keeps an async stream. (`receiver-drain`)
- call it in place as the receiver drain `std::iter::from_fn(|| receiver.try_recv().ok()).find_map(..)`. Called in place, its source, end and consumer stand in one expression the iterator can't escape. (`receiver-value`)
- repeat a literal, as in `[0u8; N]`; for a computed value, write the elements out or build the array with `std::array::from_fn` (`repeat`)
- build the collection in one expression, `BTreeSet::from([first, second])` or `rows.iter().map(|row| (row.key, row.value)).collect()`; for a fixed set of keys, declare a struct with a field per key (`repeated-dict-key-assignment`)
- Use `any` for `||` and `all` for `&&` over like items. Keep work lazy and in order with `keys.iter().map(load).any(is_expired)`. Keep direct method calls when the compiler proves they test different named types. An array of calls evaluates every call up front. (`repeated-function-or-chain`)
- Order first-match integer thresholds strictly. Increase upper bounds and decrease lower bounds. Preserve intentional overlaps in general priority tables. (`threshold-order`)
- map each item to its result with one `match` and collect from an iterator over the input, `source.chars().map(Token::of).collect()`; the iterator keeps the position, and `enumerate` gives it where a result needs it (`tokenizer-char-append-branch`)
- iterate the iterator itself, `for entry in entries.iter().filter(..)`; when the loop changes the collection it reads, write the change as one call such as `retain` (`unnecessary-list-call`)
- declare a struct with an `Option` field per key and fill it in one literal, `Fields { name, port }`; a map built from items comes from one `collect`, `rows.iter().map(|row| (row.key, row.value)).collect()` (`update-if-present-dict`)
- Build a new collection with `filter`, `map` and `collect`. For fallible items use `collect::<Result<Vec<_>, _>>()?`. To add to an existing collection use `extend` when the order and duplicate policy agree. Preserve which updates survive failure. (`verbose-dict-update`)
- Store related values together. The compiler permits `Option::zip` and arrays with the same static length through fresh iterators, copied, cloned and map. Test the intended order independently. For intentional truncation, document the limit in a reviewed exception. (`zip-pairs-by-position`)

## Text

- parse into the type you need and match the `Result`; the parser checks the whole format, the `.` test only one character of it (`manual-float-dot-check`)
- match `strip_prefix` or `strip_suffix`, `match line.strip_prefix(MARK) { Some(rest) => rest, None => line }` (`manual-removeprefix-replace`)
- keep the relative path a `Path` from `strip_prefix`, and join its `components()` with `/` where text is needed (`oswalk-relpath-sep-replace`)
- test only `text.trim().is_empty()` (`redundant-blank-check`)
- take a `&str` from the caller, return an owned `String`, or name the cases in an enum; `&'static str` stays only as a field of a struct that is the row type of a `const` table beside it, `const DEVICES: &[Row]`, and is built nowhere but in that table. A row then says everything about one item, where an enum would need one `match` per column. (`static-str`)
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
- build the same code on every target, and branch at run time on `std::env::consts::OS` where behaviour differs by platform (`cfg-predicate`)
- keep `#[must_use]` on results that callers need. Give ignored fixture tests a reason and run them in the fixture job. Remove attributes that silence checks (`construct-attribute`)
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
- `too-many-arguments-threshold` is `4`.
- `max-struct-bools` is `0`.
- `max-fn-params-bools` is `0`.
- Not `hashbrown::DefaultHashBuilder`: hashes in a nondeterministic order; fix: use alloc::collections::BTreeMap or BTreeSet.
- Not `core::cell::Cell`, `core::cell::RefCell`, `core::cell::OnceCell`, `core::cell::LazyCell`, `core::cell::UnsafeCell`, `core::sync::atomic::AtomicBool`, `core::sync::atomic::AtomicI8`, `core::sync::atomic::AtomicI16`, `core::sync::atomic::AtomicI32`, `core::sync::atomic::AtomicI64`, `core::sync::atomic::AtomicIsize`, `core::sync::atomic::AtomicU8`, `core::sync::atomic::AtomicU16`, `core::sync::atomic::AtomicU32`, `core::sync::atomic::AtomicU64`, `core::sync::atomic::AtomicUsize`, `core::sync::atomic::AtomicPtr`, `std::sync::Mutex`, `std::sync::RwLock`, `std::sync::OnceLock`, `std::sync::LazyLock`, `tokio::sync::Mutex`, `tokio::sync::RwLock`, `tokio::sync::OnceCell`, `parking_lot::Mutex`, `parking_lot::RwLock`, `std::sync::Condvar`: holds mutable shared state; fix: return a new value instead.
- Not `hashbrown::HashMap`: iterates in hash order; fix: use alloc::collections::BTreeMap.
- Not `hashbrown::HashSet`: iterates in hash order; fix: use alloc::collections::BTreeSet.
- Not `bytes::Buf`: reads advance the buffer, so a result depends on evaluation order; fix: split the bytes with `split_at_checked` and match the parts.
- Not `serde_json::Value`, `serde_json::Map`, `serde_json::value::RawValue`, `serde_yaml::Value`, `serde_yaml::Mapping`, `serde_yaml_ng::Value`, `serde_yaml_ng::Mapping`, `serde_yml::Value`, `serde_yml::Mapping`, `toml::Value`, `toml::Table`, `serde_value::Value`, `rmpv::Value`, `rmpv::ValueRef`, `serde_cbor::Value`, `ciborium::value::Value`: represents untyped data; fix: define a type for the payload.
- Not `serde_json::to_value`, `serde_json::from_value`, `serde_yaml::to_value`, `serde_yaml::from_value`, `serde_yaml_ng::to_value`, `serde_yaml_ng::from_value`, `serde_yml::to_value`, `serde_yml::from_value`, `serde_value::to_value`, `serde_cbor::value::to_value`, `serde_cbor::value::from_value`: converts through untyped data; fix: serialize or deserialize a declared type directly.
- Not `core::option::Option::map_or`, `core::option::Option::map_or_else`, `core::option::Option::unwrap_or_else`, `core::option::Option::is_some_and`, `core::option::Option::is_none_or`, `core::result::Result::map_or`, `core::result::Result::map_or_else`, `core::result::Result::unwrap_or_else`, `core::result::Result::is_ok_and`, `core::result::Result::is_err_and`, `bool::then`, `bool::then_some`: hides a choice in a call; fix: write a `match` or an `if`.
- Not `str::split_at`: panics past the end or off a char boundary; fix: use `split_at_checked` and match the result.
- Not `slice::split_at`: panics past the end; fix: use `split_at_checked` and match the result.
- Not `slice::split_at_mut`: panics past the end; fix: use `split_at_mut_checked` and match the result.
- Not `bytes::Buf::get_u8`, `bytes::Buf::get_i8`, `bytes::Buf::get_u16`, `bytes::Buf::get_u16_le`, `bytes::Buf::get_u16_ne`, `bytes::Buf::get_i16`, `bytes::Buf::get_i16_le`, `bytes::Buf::get_i16_ne`, `bytes::Buf::get_u32`, `bytes::Buf::get_u32_le`, `bytes::Buf::get_u32_ne`, `bytes::Buf::get_i32`, `bytes::Buf::get_i32_le`, `bytes::Buf::get_i32_ne`, `bytes::Buf::get_u64`, `bytes::Buf::get_u64_le`, `bytes::Buf::get_u64_ne`, `bytes::Buf::get_i64`, `bytes::Buf::get_i64_le`, `bytes::Buf::get_i64_ne`, `bytes::Buf::get_u128`, `bytes::Buf::get_u128_le`, `bytes::Buf::get_u128_ne`, `bytes::Buf::get_i128`, `bytes::Buf::get_i128_le`, `bytes::Buf::get_i128_ne`, `bytes::Buf::get_uint`, `bytes::Buf::get_uint_le`, `bytes::Buf::get_uint_ne`, `bytes::Buf::get_int`, `bytes::Buf::get_int_le`, `bytes::Buf::get_int_ne`, `bytes::Buf::get_f32`, `bytes::Buf::get_f32_le`, `bytes::Buf::get_f32_ne`, `bytes::Buf::get_f64`, `bytes::Buf::get_f64_le`, `bytes::Buf::get_f64_ne`: reads advance the buffer, so a result depends on evaluation order; fix: split the bytes with `split_at_checked` and match the parts.
- Not `core::iter::Iterator::for_each`, `core::iter::Iterator::try_for_each`: runs an effect per item in a closure; fix: write a `for` loop.
- Not `serde_json::json`: builds untyped JSON; fix: serialize a declared type.
