# Rust data guarantees

Construction establishes the invariants the core needs. Functions use those
invariants directly. Keep an independent observation when it can disagree with
the core. A test that calculates its expectation with the code under test
loses that independence.

## Make the result of a traversal clear

Choose the expression by the question it answers. Use `map` for one value
per item, `filter` for membership, `any` or `all` for a predicate and
`find` for the first match. Keep a projection inline. Give a decision
with several steps a name. Choose the form that makes evaluation order,
state and failure easiest to see. Speed and line count come second.

### Preserve failure and stopping order

A missing value and a failed read carry different information. Use
`filter_map` for intentional absence. Flattening an iterator of `Result`
silently skips failures. When every row is required, write
`rows.map(decode).collect::<Result<Vec<_>, _>>()?`.

A search can finish earlier. Give the decision a name and stop at the
first match or error. In this search, each row wraps a current or
archived record.

```rust
fn candidate(row: Result<Row, ReadError>) -> Option<Result<Record, ReadError>> {
    match row {
        Ok(Row::Current(record)) => Some(Ok(record)),
        Ok(Row::Archived(_)) => None,
        Err(error) => Some(Err(error)),
    }
}

let current = rows.find_map(candidate).transpose()?;
```

Here `None` means keep searching. The caller receives a current record,
an error or a clean miss. Test an error before a match, an unread
error after a match and an empty input. For a search that permits a
particular error, match that case explicitly and propagate the others.

Keep work lazy when a later value might never be needed.
`keys.iter().map(load).any(is_expired)` stops loading at the first expired
item. Building an array of calls would load every item first.

Look at the types before turning repeated questions into a list.
An order can include several independent choices. Each field has its
own type. Ask directly whether the order leaves every choice open.

```rust
order.colour.is_none()
    && order.size.is_none()
    && order.material.is_none()
    && order.finish.is_none()
```

An array of predicate results would check all four fields even when
the first one fails. Use `all` for a collection of items of one type.

### Pass the state to the next step

Use `fold` for one final value and `try_fold` when a step may stop early.
Keep the state and the last observation together when both matter.

```rust
let played = inputs.iter().fold(initial, Playback::advance);
```

Here `Playback::advance` takes the previous playback and one input and
returns the next playback. An empty sequence leaves `initial` intact.
A step with no output clears the previous output. Use `scan` to yield
successive values. Its `None` stops ordinary iteration, so a step that
yields an absent value and continues must return `Some(None)`.

For ordered actions, put the transition in a named method and call it in
a `for` loop. Keep each `?` at the point where processing stops. Check
which earlier writes are visible on failure. Reading only the last input
would skip earlier transitions.

## Choices

1. Pass an enum intact across a call. If the receiver needs fewer cases,
   project once into one narrower type. Reject interfaces that split a choice
   into arguments and then reconstruct the same choice. Passing two independent
   observations to a renderer is fine.
2. After loading related lists, check correspondence once and retain paired
   records or a type guaranteeing that correspondence. Reject a missing partner
   on either side. A length assertion followed by indexing or iterator zip
   leaves the relationship outside the type. Equal array lengths prove equal
   counts. A shared key or construction still has to establish the order.
3. When each member of a fixed key set has one answer, use an exhaustive match
   or a total keyed table. An absent answer can be a value in that table.
   Reject duplicate or missing keys during admission. Preserve ordered search
   for genuine priority and test the outcome when two entries qualify.

### Name the cases that can fall through

When a guard fails, name the variants that share its fallback. A request
for another session can be ignored. A status request still needs a reply.

```rust
fn decide(request: Request, active: u8) -> Decision {
    match request {
        Request::Start(id) if id == active => Decision::Start,
        Request::Stop(id) if id == active => Decision::Stop,
        Request::Start(_) | Request::Stop(_) => Decision::Ignore,
        Request::Status => Decision::Reply,
    }
}
```

Adding a variant now requires a decision. A final `_` would silently
ignore it. Check the next arm that can match each failed guard. An
intervening case for one particular ID can change the result. If a
missing request and a refused request have different meanings, keep
their outcomes separate.

### Select data before a shared call

When a local value selects one constant argument to a shared call, name
the selected value. Check that moving the call preserves evaluation order
and the lifetime of every value the call observes.

```rust
let mask = match part {
    Part::Opening => OPENING_MASK,
    Part::Delivery | Part::Flashback => STORY_MASK,
    Part::Ending => END_MASK,
};
rows.admit(borrowed, mask);
```

The match states which mask each part uses. The call states what happens
for every part. Keep separate calls when one case skips the update, uses
another receiver or needs a different operation. A constructor such as
`Point::new(3, 5)` can stay in an arm that supplies a value. Keep the call
inside the match when it needs a temporary to stay alive. For example,
moving a receive after a match on a tuple that owns the last sender
can close the channel before the receive. Preserve individual call
sites when a method observes its caller's location.

### Map different concepts explicitly

A count of waiting requests selects a pace. Give that relationship its own
match or named table. Indexing a list of every pace lets a new variant change
the answer for an existing count.

```rust
match waiting.get() {
    0 => Pace::Rest,
    1 => Pace::Walk,
    2 => Pace::Run,
    3 | 5.. => Pace::Jog,
    4 => Pace::Sprint,
}
```

Check the last special case and the first count beyond it. Keep positional
access when the input is a position, such as the next step in a sequence.

### Name the mode of a shared operation

When two variants bind the same payload, run the same steps and differ only
in a mode, put that mode in the payload. A caller can bind the mode in the
first match. Keep separate variants when they require different checks or steps.
If one arm bills a member and another revokes access, match those cases
separately even when both carry the same account ID.

```rust
enum Mode { Ordinary, Held }

enum Cadence {
    AroundService { before: Turns, mode: Mode, after: Turns },
    WithoutService(Turns),
}
```

The caller runs the first turns, resolves the mode against the resulting
state, services the request and runs the remaining turns. Without service
there is no mode. Exercise both modes and the case without service.

### Group a configuration by key

When callers select related settings with the same key, prefer a single
record for each key. For example, store `EnumMap<Axis, Slide>` with a length
and speed in each `Slide`. Read the record once.

```rust
let slide = rules.slides[axis];
let speed = arrival.speed.unwrap_or(slide.speed);
advance(slide.length, speed);
```

A shared key alone gives no reason to combine independently owned maps.
Check independent overrides and the encoded identity of saved rules.
When storage has its own contract, a method can return the selected record.

### Put first-match priority in the data

When the first eligible row wins, put the input and action together
in priority order. Use one search. Each row below binds a key to an action.

```rust
const PRIORITY: &[Binding] = &[
    bind(Key::Accept, Action::Choose),
    bind(Key::Up, Action::Move(Step::Up)),
    bind(Key::Down, Action::Move(Step::Down)),
    bind(Key::Cancel, Action::Back),
];

PRIORITY.iter()
    .find(|row| pressed.contains(row.key))
    .map(|row| row.action)
    .unwrap_or(Action::Idle)
```

Press Accept and Up together and check that only Choose runs. Also test
no eligible keys. Keep separate steps in a menu that moves before choosing
the new item. A search stops early, so check that later tests have no
required effects.

### Require one winner among competing rules

When rows can defeat one another, every reachable nonempty set of eligible
rows must have exactly one unbeaten row. An upper limit of one lets a cycle
through. If A beats B, B beats C and C beats A, no row wins even though
no pair defeats each other.

In a test, enumerate reachable combinations when the input is finite and
small enough. Collect all unbeaten rows before checking the choice.

```rust
let winners: Vec<&Contender> = eligible.iter()
    .filter(|row| !eligible.iter().any(|other| can_defeat(other, row)))
    .collect();
if eligible.is_empty() {
    assert_eq!(choice, fallback);
} else {
    assert_eq!(winners.len(), 1, "eligible {eligible:?}, winners {winners:?}");
    assert_eq!(winners.first().map(|row| row.id), Some(choice));
}
```

For larger inputs, show why the relation gives one winner and test overlaps,
ties and cycles. Report the eligible rows even when the winners list is
empty. Keep an explicit fallback for no eligible rows. A priority list can
select the first matching row by design. Several matching rows can also
contribute effects when the rules call for all of them.

### Order thresholds and test the change at each limit

A first-match search for an upper bound needs strictly increasing limits.
For lower bounds, use strictly decreasing limits. Equal or reversed limits
hide a row. General priority tables can have overlapping conditions.

```rust
fn step(value: u16) -> Option<i16> {
    BANDS.iter().find(|band| value < band.below).map(|band| band.step)
}

#[test]
fn steps_change_at_the_exclusive_limits() {
    assert_eq!(BANDS.map(|band| band.below), [3072, 8192]);
    assert_eq!(step(3071), Some(16));
    assert_eq!(step(3072), Some(32));
    assert_eq!(step(8191), Some(32));
    assert_eq!(step(8192), None);
}
```

Choose expected inputs and results independently of the table. A limit
shifted by one can still pass the order check. For an inclusive upper bound
test equality and the next representable value. Check the final fallback
when reachable. Validate order on admission for tables loaded at runtime.

### Let a sequence own its progression

When several states advance through the same steps, give the step type
one successor operation. Let each state choose its outcome at the end.

```rust
impl Step {
    const fn next(self) -> Option<Self> {
        match self {
            Self::First => Some(Self::Middle),
            Self::Middle => Some(Self::Last),
            Self::Last => None,
        }
    }
}

match motion {
    Motion::Rising(s) => s.next().map(Motion::Rising).unwrap_or(Motion::High),
    Motion::Falling(s) => s.next().map(Motion::Falling).unwrap_or(Motion::Low),
    Motion::High | Motion::Low => motion,
}
```

Check an intermediate step and each distinct completion. Keep separate
paths when a state skips or reverses steps or depends on another input.

### Choose the order before traversal

Use a hash collection for membership or lookup. When the order of keys
defines the result, use a `BTreeMap` or `BTreeSet`. When a different order
matters, name it explicitly. For example, to take the first two scores in
player order, traverse the roster and look up each score by player.
Taking two entries from a hash map and sorting them still leaves the
choice of players to the hash table.

### Verify complete traversals

When a traversal promises every member exactly once, derive the members
from the closed type or verify coverage and uniqueness. A fixed length
alone still allows a duplicate to replace a missing member. Use `ALL` or
a name such as `ALL_BY_TURN` for a complete list of unit variants.

```rust
impl Group {
    const ALL_BY_TURN: [Self; 3] = [Self::Main, Self::Side, Self::Last];
}
```

For other representations, compare the list with an independent enumeration
of the type. A derived `enum_map::Enum` implementation provides every key for this test.

```rust
let order = Group::IN_TURN_ORDER;
let members = EnumMap::<Group, ()>::default();
assert_eq!(order.len(), members.len());
let missing = members.iter()
    .map(|(key, ())| key)
    .find(|key| !order.contains(key));
assert_eq!(missing, None);
```

Check meaningful order separately. Swapping two groups preserves coverage
and can change which group takes the last free resource. Keep deliberate
subsets and schedules with repeated turns under their own names.

### Bound searches over repeating data

A search over a repeating sequence needs a finite bound or a type that
guarantees the search will stop. To find the next item in a finite order,
append the first item once. A cursor at the end then reaches the first
item. A missing cursor reaches the fallback.

```rust
let wrap = order.clone().take(1);
order.chain(wrap)
    .skip_while(|&&item| item != from)
    .nth(1)
    .copied()
    .unwrap_or(from)
```

Check empty and single-item lists, a missing cursor in a nonempty list and
wraparound in both directions. With `cycle().skip_while(...).take(1)` the
limit applies only after the search finds a match. Keep deliberate streams
and bounded repetitions such as `cycle().take(count)`.

### Construct the consequences of a transition together

When a transition determines both the next state and a one-time effect,
have the caller select one transition. For example, a caller issues
`Finish::Lock.issue()`. Only the transition decides which effect goes with
the destination.

```rust
enum Finish { Lock, Release }

impl Finish {
    fn issue(self) -> Turn {
        match self {
            Self::Lock => Turn {
                phase: Phase::Locked,
                effect: Some(Effect::Stand),
            },
            Self::Release => Turn {
                phase: Phase::Released,
                effect: Some(Effect::Release),
            },
        }
    }
}
```

Check each resulting state and effect together. On the next turn, check
that remaining in the state does not repeat the effect. Preserve independently
chosen effects and test their combinations. Keep measured expectations
independent of the transition code.

### Keep predicate answers local

A predicate answers a question at the point of decision. A caller can
ask `timer.is_finished()` twice without ticking the timer. Take shared
references for borrowed inputs. For an operation that advances state,
name the action and the outcome the caller needs.

```rust
struct Timer {
    remaining: u16,
}

enum Tick {
    Counting,
    ReachedZero,
}

impl Timer {
    fn is_finished(&self) -> bool {
        self.remaining == 0
    }

    fn tick(&mut self) -> Tick {
        self.remaining = self.remaining.wrapping_sub(1);
        match self.remaining {
            0 => Tick::ReachedZero,
            _ => Tick::Counting,
        }
    }
}
```

Here a tick from one reaches zero. The next tick wraps to the maximum.
Keep the event distinct from checking whether a stopped timer is at zero.
Pass through an existing outcome type when it already describes the action.
When a decision travels to another operation or survives a turn, give its
cases names.

If an action can fail, return `Result<(), E>` when success needs no
payload. Keep the error from the failed step. For example, a balance
can check the next total with `checked_add(amount).ok_or(Fault::Overflow)?`
before writing it. Test that overflow leaves the balance unchanged.
A successful step can also yield no value. Use `Result<Option<T>, E>`
when the caller needs to distinguish that outcome from failure.

Use `filter` to select a value. Apply an impact or consume a pending event
in a named step. Preserve the order and skipped evaluations of `&&` and
`||`. Check both the result and the next state when a step is skipped.
Review aliases, nested borrows and interior mutation separately. The
signature check sees direct mutable references on Boolean functions.

Keep a primitive integer mask as a number. In `bits & !mask`, the
complement clears the selected bits without making a Boolean choice.

## Data and tests

4. A test promising a sequence must decode a nonempty sequence of paired
   actions and expectations. Require at least one case in every group a test
   promises to run. An expected result can itself be empty. Exercise empty
   input, a missing expectation, a wrong expectation and a valid one-step case.
5. Decode structured values directly into their types, including authored
   test vectors. Use a variant with a checked count for a delayed action.
   Reject text mini-languages, formatting an ID to parse it later, and wrappers
   that merely postpone parsing. Keep free text as text. Decode independent
   external formats at their respective boundaries.
6. Share a quantity type when values are interchangeable and behave the
   same way at the limits. Split a timer that wraps from one that stops at zero.
   Two palette banks may both accept rows zero through seven. If crossing
   banks selects the wrong row, give each bank its own newtype over the
   same bounded value. A type alias preserves interchangeability.
   Test a crossed call, zero and both sides of each bound. Check that
   decoding rejects every value the constructor refuses. A transparent
   decoder relies on the field type to enforce the range.
7. Represent mutually exclusive reports as an enum with case-specific payloads.
   Include the result the caller needs in the corresponding case. Independent
   effects can occur together and belong in separate fields. Test ordering
   when more than one effect occurs.

### Select fixture tests in the runner

Keep parser tests runnable with in-memory examples. Put checks that read
repository documents in a named integration target. A job with those
documents selects the target. Once selected, the test must check its inputs.

A guard such as `if !marker.is_file() { return Ok(()); }` can hide a
missing document or a permission error behind a passing test. Read the
required file directly and let the test report either failure.

```rust
#[test]
fn documented_entries() -> std::io::Result<()> {
    let text = std::fs::read_to_string("docs/entries.md")?;
    check_entries(&text)
}
```

Remove a required document and verify that the selected test fails.
Repeat with the unrelated marker missing. For a genuinely optional file,
match `ErrorKind::NotFound` explicitly and propagate other errors.

### Let the expectation decide what to check

Use the standard `assert_eq!` and `assert_ne!` in tests. Compare the
observed value with an independently chosen expectation. A local macro
with the same name can evaluate both expressions and skip the comparison.
Change one expected value and check that the test fails at that call.

Match the expected outcome first. Returning early when the actual frame
is missing can silently skip every expected piece. Give the pieces to the
case that can publish them.

```rust
enum ExpectedFrame {
    Refused,
    Unpublished,
    Published { pieces: Option<Vec<Piece>> },
}
```

Only a published frame can satisfy `Published`. Within that case, `None`
leaves the pieces unchecked and `Some(Vec::new())` requires zero pieces.
Reject pieces attached to a refusal or an unpublished frame during
decoding. Test a missing frame, a wrong piece and a valid empty frame.

## Ownership

8. When authors invent names, allow a typed name as the lookup key. The
   owner alone constructs a distinct checked reference after resolving a
   name. Validate saved names against the receiving owner on restore. Test
   unknown names and references of the wrong kind. Use a closed enum for a
   fixed vocabulary.
9. Use From for lossless integer conversion and TryFrom for checked conversions.
   When From is unavailable in constant evaluation, allow a lossless cast only
   in a shared, explicitly typed const conversion function whose body is the
   direct widening of its sole argument. The input type must fit on every
   supported target. Keep other casts forbidden. Bounded types expose COUNT,
   the inclusive range size, so callers need no byte assembly or offset math.
10. Check an authored field fixed by other fields on admission, then derive
    it in the admitted state from the determining fields. Reject contradictory
    input. Keep independently variable fields, external evidence and observed
    test expectations separate. Verify that changing a genuinely independent
    field survives a round trip.

### Check the combined length before writing runs

A shared iterator can stop early during `take(run.cells)`. Short runs can
also leave old data in the destination. Validate the entire plan before
the first write. Count explicit gaps and retained regions exactly once.

For a fixed number of runs, let the plan own the array. Subtract the
retained suffix from the map capacity and require the runs to fill
exactly the remaining space.

```rust
struct FillPlan {
    runs: [Run; RUN_COUNT],
}

impl FillPlan {
    const fn keeping_last(runs: [Run; RUN_COUNT], keep: usize) -> Option<Self> {
        let Some(space) = MAP_CELLS.checked_sub(keep) else { return None };
        match remaining_cells(&runs, space) {
            Some(0) => Some(Self { runs }),
            Some(_) | None => None,
        }
    }
}

const fn remaining_cells(runs: &[Run], capacity: usize) -> Option<usize> {
    let Some((first, rest)) = runs.split_first() else { return Some(capacity) };
    let Some(space) = capacity.checked_sub(first.cells) else { return None };
    remaining_cells(rest, space)
}

const PLAN: FillPlan = FillPlan::keeping_last(RUNS, 1)
    .expect("fill all but the last cell");
```

Have the writer accept the checked plan and a destination of the promised
size. For long or variable input, use an iterative checked fold at admission.
Test an exact fit, a shortfall, an excess, overflow and an impossible suffix.
Verify retained cells stay unchanged. Keep intentional best-effort writes
when partial progress is part of the contract.

### Reject invalid authored quantities during constant evaluation

Construct checked quantities where the data is written. A fallback on
constructor failure can turn a mistyped zero into a valid one-frame delay.
The helper that receives a duration can accept the checked type directly.

```rust
use core::num::NonZeroU16;

const AT_ONCE: NonZeroU16 = NonZeroU16::MIN;
const LATER: NonZeroU16 = NonZeroU16::new(16).expect("positive delay");
const DELAYS: [NonZeroU16; 2] = [AT_ONCE, LATER];
```

Use the quantity's checked constant constructor when it has one. Compile
the minimum and maximum and check that an out-of-range value fails to
compile. If an input format assigns zero a special meaning, decode that
case explicitly before validation. Preserve specified saturation and
defaults for omitted input.

## Admission and restoration

Keep the failure of a fallible call visible. When the caller only needs
to know whether a write succeeded, use `let _ = save()?;` to propagate
the error and discard the success value. If the failure needs context,
return a named error that identifies the failed operation.

Validate each input path, including synthetic inputs, before admitting a value.
Require unique declarations even when the repeated values agree. Preserve
authored order when it decides a result. Resolve current references against
the receiving owner. Rebuild derived indexes from the admitted rows. Keep
buffer lengths, nonzero divisors and legal phase transitions in the types
that own them. Expose slices when callers may replace elements.

A batch operation names its commit point. Exercise a failure at the last
element and compare all state the operation promises to preserve. A pending
request needs an explicit outcome before its owner can publish the result.
Carry the producer's error through a callback. Use a reply type that names
only the outcomes available for that request.

Read and write only the current project-owned representation. Remove obsolete
readers, defaults and compatibility tests when the representation changes. Keep external
observations independent and follow each genuine external format. Exercise
each current codec and check the next operation after restoration. Make
different binary purposes distinct Rust types. Use ordered keys for canonical
output and explicit optional values in positional records.

When an external integer represents both a count and a special case,
decode it into a named enum. A countdown might accept 0 through 32,768
as a bounded count and 65,535 as `ExpiredFromZero`. Reject 32,769 and
every other unused code. Check that each admitted code encodes unchanged
and each state survives encoding and decoding. Test the transition from
zero separately from restoration of the expired state.

For fixtures, require an explicit expectation and compare every supplied field
at the promised precision. Use Debug formatting for failure messages. Share
the production input wiring and keep expected outputs independent. Test
simultaneous inputs and one-to-many results in order. Include cases that reach
the final representable step, including one-shot events.

### Carry the selected settings through the whole operation

Choose the variant at the caller. Give its settings to the shared mechanism
when creating state, checking a save and advancing the restored state.
Keep independently configurable scenes separate. At a handoff, check that
the receiving scene can use any state carried across.

For example, one palette allows eight active effects and another allows
three. Build both states. Each should load and advance with its own settings.
For each mismatch, check the promised failure at admission and verify that
nothing was published. Compare the first restored step with uninterrupted
play, including a step that holds the current picture. A reset that always
uses factory settings should name that choice.

### Resolve a named asset once

If a key names a single drawing, its owner checks uniqueness and usability.
A validator that skips unusable matches may accept a later drawing while
the renderer displays the first one. Reject a duplicate even if one drawing
is empty. Have both callers use the same checked table or resolved reference.

Exercise a missing key, an empty drawing, both orders of a duplicate and
two distinct valid keys. Check which drawing reaches the output. For a
priority list, keep the order and test which eligible row wins.

### Check each program for the role it serves

A pulse must repeat while a splash must finish. If both use the same
instructions, keep one interpreter and check each program when constructing
or decoding it. Give callers a type that promises the required behavior.

```rust
struct Effects {
    pulse: LoopingClip,
    splash: FiniteClip,
}

fn effects(pulse: Clip, splash: Clip) -> Result<Effects, InvalidClip> {
    Ok(Effects {
        pulse: LoopingClip::try_from(pulse)?,
        splash: FiniteClip::try_from(splash)?,
    })
}
```

For a simple sequence, require at least one display step with positive
duration, followed by a jump to the first step for a pulse or a stop for a
splash. Reject early stops, bad targets and swapped endings. A richer
instruction set may require checking all reachable paths. Keep general
programs where callers accept either outcome. Allow an empty sequence
only where the role defines what it does.

### Restore one consistent position

When a cursor determines elapsed time, derive the marker age from that
cursor. If the saved format carries both, validate the cursor against the
current program and check the age before resuming. For a finite sequence
with a saturating marker, add completed durations to time in the current
step using the same arithmetic as playback.

```rust
fn marker_age(completed: &[Hold], elapsed: u16) -> u16 {
    completed.iter().fold(elapsed, |age, hold| age.saturating_add(hold.ticks))
}
```

Change only the saved age and verify that restore rejects the mismatch.
Compare the next step and its effects with uninterrupted playback. Check
that the cursor can advance past saturation. For a wrapping marker, test
the last value and zero. Keep a separate clock when the same position can
have different ages, for example after a loop or a pause.

### Reject excess input before collecting a bounded sequence

Applying `take(MAX)` before checking length makes an oversized sequence
indistinguishable from an exact fit. Pass a vector straight to the checked
constructor. For an iterator, read at most one extra item to expose the
excess even when the source is infinite.

```rust
impl<T, const MAX: usize> Batch<T, MAX> {
    pub fn gather(items: impl IntoIterator<Item = T>) -> Option<Self> {
        Self::new(items.into_iter().take(MAX.saturating_add(1)).collect())
    }
}
```

Have `new` reject lengths above `MAX`. Test zero capacity, an exact fit and
one extra item through construction and decoding. If callers deliberately
want a prefix, offer an explicit operation such as `gather_truncated`.
Keep limits on rendering work and page size where partial results are
part of the contract.

## Arithmetic

Use standard Add and Sub for concrete local operands when the result has
one meaning and the operation is defined across the full input range. A point
plus a displacement yields a point. Subtracting two points can yield a
displacement when they share a coordinate system. Keep conversions between
coordinate systems explicit. Name checked, saturating or wrapping behavior
when the caller must choose a policy. A timer tick that changes phase belongs
to the timer. Test both ends of the range.

Write `point + shift` and `point - shift` at the call site. Keep
`clippy::arithmetic_side_effects` enabled where the project requires it.
In the caller’s Clippy configuration, name each ordered pair of operand
types that has a total operation. For example, within the defining crate use

```toml
arithmetic-side-effects-allowed-binary = [
    ["picture::Point", "picture::Shift"],
]
```

Use the defining module path. A caller in a different crate includes the
crate name in both paths. Avoid wildcards and primitive operands. Clippy
applies each pair to every binary arithmetic operator. The
`domain-arithmetic` check restricts the local pair to addition and
subtraction. It checks how the operation is called. The implementation and
its tests establish the overflow policy.

## Checking a change

Run the [compiler inventory](rust-inventory.md) over all targets. A review
candidate identifies where to follow a caller to the owner, then to a test
that distinguishes the cases above. A sequence comparison can be a test of
two independent observations. A search can implement priority. Establish
which behavior the API promises before classifying such findings. Add a
negative test for each retained guarantee and keep one legal counterexample
for every new diagnostic.
