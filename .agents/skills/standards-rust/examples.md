# Examples of the Rust standards

## `bool-literal`

Fails:

```rust
const HAS_STATE: fn() -> bool = || false;
```

Passes:

```rust
const fn has_values() -> bool { RANGE.is_some() }
```

## `construct-expr-const-block`

Fails:

```rust
const fn const_block() -> u8 { const { 7 } }
```

Passes:

```rust
fn row<const N: u16>() { const { assert!(N <= 7); } }
```

## `construct-expr-infer`

Fails:

```rust
fn drain(mut rx: Inbox) { _ = rx.try_recv(); }
```

Passes:

```rust
fn drain(mut rx: Inbox) -> Result<(), Closed> { let _ = rx.try_recv()?; Ok(()) }
```

## `drop-discard`

Fails:

```rust
fn answer(reply: oneshot::Sender<HostSeq>, head: HostSeq) { drop(reply.send(head)); }
```

Passes:

```rust
fn answer(reply: oneshot::Sender<HostSeq>, head: HostSeq, guard: Lease) { let _ = reply.send(head); drop(guard); }
```

## `drop-fn`

Fails:

```rust
fn sent(reply: Reply) -> Result<(), Lost> { reply.send().map(drop) }
```

Passes:

```rust
fn sent(reply: Reply) -> Result<(), Lost> { let _ = reply.send(); Ok(()) }
```

## `name-words`

Fails:

```rust
fn read_retry_delay_ms(attempt: Attempt) -> u64 { attempt.delay() }
```

Passes:

```rust
fn retry_delay(attempt: Attempt) -> Duration { attempt.delay() }
```

## `predicate-name`

Fails:

```rust
impl Timer { fn is_finished(&mut self) -> bool { self.remaining = self.remaining.wrapping_sub(1); self.remaining == 0 } }
```

Passes:

```rust
impl Timer { fn is_finished(&self) -> bool { self.remaining == 0 } }
```

## `array-value`

Fails:

```rust
fn mutable_literal() -> External { let mut values = [1, 2]; borrow(&mut values) }
```

Passes:

```rust
fn git(cmd: Command) -> Command { cmd.args(["init", "-q"]) }
```

## `assign-field`

Fails:

```rust
impl Log { fn head(&self, seen: Seen) { seen.seq = self.head; } }
```

Passes:

```rust
impl Log { fn on(&mut self, msg: Msg) { self.head = msg.seq; } }
```

## `construct-item-static`

Fails:

```rust
static GREETING: &str = "hello";
```

Passes:

```rust
const ACTIVE: Code = code(Mode::Active);
```

## `construct-item-static-mut`

Fails:

```rust
static mut COUNT: u8 = 0;
```

Passes:

```rust
const LIMIT: u8 = 7;
```

## `ident-at`

Fails:

```rust
fn mutable(value: u64) -> Option<u64> { match value { mut number @ 3 => Some(number), _ => None } }
```

Passes:

```rust
fn opened(event: Event) -> Option<Event> { match event { open @ Event::Open { .. } => Some(open), Event::Closed => None } }
```

## `let-mut`

Fails:

```rust
async fn body(mut reader: Reader) -> Result<Vec<u8>, Lost> { let mut buf = Vec::new(); reader.read_to_end(&mut buf).await.map_err(Lost::Read)?; Ok(buf) }
```

Passes:

```rust
fn command() -> Command { let mut cmd = Command::new("ls"); cmd.kill_on_drop(true); cmd }
```

## `shared-pattern`

Fails:

```rust
fn mutable_reference(value: &mut External) -> External { match value { &mut whole => whole } }
```

Passes:

```rust
fn reference(provider: &Provider) -> u8 { match provider { &Provider::Claude => 1, &Provider::Codex => 2 } }
```

## `state-clone`

Fails:

```rust
#[derive(Debug, Clone)] struct Session { turns: Turns } impl Session { fn on(&mut self, turn: Turn) { self.turns = self.turns.with(turn); } }
```

Passes:

```rust
#[derive(Debug, Clone)] struct Host { name: Name } impl Host { fn renamed(self, name: Name) -> Self { Self { name, ..self } } }
```

## `bool-bound`

Fails:

```rust
fn check(n: u8) { consume(n > 1); }
```

Passes:

```rust
fn is_ready(n: u8) -> bool { n > 1 }
```

## `break`

Fails:

```rust
async fn drive(inbox: Inbox) -> Outcome { loop { match inbox.recv().await { Some(msg) => handle(msg), None => break } } }
```

Passes:

```rust
async fn drive(inbox: Inbox) -> Outcome { let mut state = Turns::new(); loop { match inbox.recv().await { Some(Msg::Done(outcome)) => break outcome, Some(msg) => state = state.on(msg), None => break Outcome::Lost } } }
```

## `choose-default`

Fails:

```rust
fn host(config: &Config) -> Host { config.host.clone().unwrap_or(Host::local()) }
```

Passes:

```rust
fn port(config: &Config) -> u16 { config.port.unwrap_or(8080) }
```

## `conditional-same-target-subscript-assign`

Fails:

```rust
impl Machine { fn arm(&mut self, ready: Ready) { if ready.is_set() { self.mode = Mode::Run; } else { self.mode = Mode::Wait; } } }
```

Passes:

```rust
impl Machine { fn arm(&mut self, ready: Ready) { self.mode = if ready.is_set() { Mode::Run } else { Mode::Wait }; } }
```

## `consecutive-if-same-variable`

Fails:

```rust
fn drive(mode: Mode) { if mode == Mode::Run { start(); } if mode == Mode::Stop { halt(); } }
```

Passes:

```rust
fn drive(mode: Mode) { match mode { Mode::Run => start(), Mode::Stop => halt(), Mode::Idle => wait() } }
```

## `construct-expr-block-labeled`

Fails:

```rust
fn size(text: &str) -> usize { 'measure: { if text.is_empty() { break 'measure 0; } text.len() } }
```

Passes:

```rust
fn size(text: &str) -> usize { let size = { text.len() }; size }
```

## `construct-expr-continue`

Fails:

```rust
fn bind(sockets: &Sockets, ports: Vec<u16>) { for port in ports { if port == 0 { continue; } sockets.bind(port); } }
```

Passes:

```rust
fn bind(sockets: &Sockets, first: u16, last: u16) { for port in RangeInclusive::new(first, last) { sockets.bind(port); } }
```

## `construct-expr-if-let`

Fails:

```rust
fn label(name: Option<&str>, kind: Option<Kind>) -> String { if let Some(name) = name { name.to_string() } else { String::new() } }
```

Passes:

```rust
fn cancel(open: Option<Approval>) { if let Some(approval) = open { approval.cancel(); } }
```

## `construct-expr-return`

Fails:

```rust
fn skip(v: Option<u8>) { let Some(n) = v else { return; }; work(n) }
```

Passes:

```rust
const fn code(mode: Mode) -> Code { match mode { Mode::Active => Code::new(7), Mode::Idle => Code::new(0) } }
```

## `construct-expr-while`

Fails:

```rust
fn spin(flag: &Flag) { while flag.is_set() { flag.wait(); } }
```

Passes:

```rust
fn bind(sockets: &Sockets, first: u16, last: u16) { for port in RangeInclusive::new(first, last) { sockets.bind(port); } }
```

## `construct-expr-while-let`

Fails:

```rust
async fn drain(mut rx: Inbox, open: Gate) { while let Some(job) = rx.recv().await && open.is_open() { job.run(); } }
```

Passes:

```rust
fn spin(flag: &Flag) { while flag.is_set() { flag.wait(); } }
```

## `construct-pat-const`

Fails:

```rust
fn check(value: u8) -> Kind { match value { const { 1 + 1 } => Kind::Two, _ => Kind::Other } }
```

Passes:

```rust
const TWO: u8 = 2; fn check(value: u8) -> Kind { match value { TWO => Kind::Two, _ => Kind::Other } }
```

## `construct-pat-ident-ref`

Fails:

```rust
fn name(host: Host) -> Name { match host { Host { ref name, .. } => name.clone() } }
```

Passes:

```rust
fn name(host: &Host) -> &Name { match host { Host { name, .. } => name } }
```

## `construct-pat-lit-bool`

Fails:

```rust
fn light(on: bool) -> Light { match on { true => Light::Bright, false => Light::Dark } }
```

Passes:

```rust
fn light(state: State) -> Light { match state { State::On => Light::Bright, State::Off => Light::Dark } }
```

## `construct-stmt-let-else`

Fails:

```rust
fn skip(v: Option<u8>) { let Some(n) = v else { return; }; work(n) }
```

Passes:

```rust
fn cancel(open: Option<Approval>) { if let Some(approval) = open { approval.cancel(); } }
```

## `construct-stmt-let-uninit`

Fails:

```rust
fn code(value: u8) -> Code { let code; code = Code(value); code }
```

Passes:

```rust
fn code(value: u8) -> Code { let code = Code(value); code }
```

## `filter-map-selection`

Fails:

```rust
fn f() { devices.filter_map(|d| d.enabled.then(|| d.id)); }
```

Passes:

```rust
fn f() { devices.filter(|d| d.enabled).map(|d| d.id); }
```

## `get-then-none-check`

Fails:

```rust
fn visit(index: &Index, key: Key) { let found = index.get(&key); if found.is_none() { miss(key); } }
```

Passes:

```rust
fn visit(index: &Index, key: Key) -> Visit { match index.get(&key) { Some(entry) => Visit::Hit(entry.label()), None => Visit::Miss(key) } }
```

## `guard`

Fails:

```rust
fn admit(open: Option<Open>) -> Result<Hello, Refusal> { match open { Some(Open::Hello(hello)) if !hello.anonymous() => Err(Refusal::WrongToken), Some(_) | None => Err(Refusal::NoHello) } }
```

Passes:

```rust
fn admit(open: Option<Open>, token: AuthToken) -> Result<Hello, Refusal> { match open { Some(Open::Hello(hello)) if hello.token == token => Ok(hello), Some(Open::Hello(_)) => Err(Refusal::WrongToken), Some(Open::Subscribe(_)) | None => Err(Refusal::NoHello) } }
```

## `guard-bound`

Fails:

```rust
fn pick(x: Item, a: Seq, b: Seq) -> Label { match x { _ if a == b => Label::Same, _ => Label::Other } }
```

Passes:

```rust
fn write(item: Option<Item>) -> Label { match item { Some(item) if matches!(item.kind(), Kind::Write) => Label::Write, Some(_) | None => Label::Other } }
```

## `guard-fallback`

Fails:

```rust
fn reply(hello: Option<Hello>, token: AuthToken, mode: Mode) -> Reply { match (hello, mode) { (Some(hello), _) if hello.token == token => Reply::Welcome, (Some(_), Mode::Strict) => Reply::Refuse, (Some(_), Mode::Open) => Reply::Guest, (None, _) => Reply::Refuse } }
```

Passes:

```rust
fn write(item: Option<Item>) -> Label { match item { Some(item) if matches!(item.kind(), Kind::Write) => Label::Write, other => Label::of(other) } }
```

## `guard-only`

Fails:

```rust
fn pick(x: Item, a: Seq, b: Seq) -> Label { match x { _ if a == b => Label::Same, _ => Label::Other } }
```

Passes:

```rust
fn label(item: Item, change: &Change) -> Label { match (item, change) { (Item::Tool { call, .. }, Change::Finish(id)) if &call == id => Label::Done, (item, _) => item.label() } }
```

## `guard-pattern`

Fails:

```rust
fn write(item: Option<Item>) -> Label { match item { Some(Item::Request { kind, .. }) if matches!(kind, Kind::Write) => Label::Write, Some(_) | None => Label::Other } }
```

Passes:

```rust
fn write(item: Option<Item>) -> Label { match item { Some(item) if matches!(item.kind(), Kind::Write) => Label::Write, Some(_) | None => Label::Other } }
```

## `if-chain`

Fails:

```rust
fn grade(score: u8, pass: u8, merit: u8) -> Grade { if score >= merit { Grade::Merit } else if score >= pass { Grade::Pass } else { Grade::Fail } }
```

Passes:

```rust
fn retry(attempts: u8, limit: u8) -> Retry { if attempts < limit { Retry::Again } else { Retry::Stop } }
```

## `if-pass-else-action`

Fails:

```rust
fn step(job: &Job) { if job.is_done() {} else { job.run() } }
```

Passes:

```rust
fn step(job: &Job) -> Step { if job.is_done() { Step::Stop } else { Step::Run } }
```

## `keyed-table`

Fails:

```rust
fn by_name(name: &str) -> Option<&Row> { DEVICES.iter().find(|row| row.name == name) }
```

Passes:

```rust
fn scan(user_agent: &str) -> Option<&Row> { DEVICES.iter().find(|row| user_agent.contains(row.marker)) }
```

## `len-arity-raise`

Fails:

```rust
fn pair(args: &[Arg]) -> Result<Pair, ArgError> { if args.len() != 2 { Err(ArgError::Count) } else { Pair::from_slice(args) } }
```

Passes:

```rust
fn pair(args: &[Arg]) -> Result<Pair, ArgError> { match args { [name, value] => Ok(Pair::new(name, value)), _ => Err(ArgError::Count) } }
```

## `lift-eq`

Fails:

```rust
fn finished(call: CallId, id: &CallId, outcome: Outcome) -> Option<Outcome> { call.eq(id).then_some(outcome) }
```

Passes:

```rust
fn probe(probes: &Probes, trans: Trans, source: SocketAddr) -> Option<&Probe> { probes.get(&trans).filter(|probe| probe.addr == source) }
```

## `loop-position`

Fails:

```rust
async fn run(inbox: Inbox) { let host = Host::new(); loop { host.on(inbox.recv().await); } }
```

Passes:

```rust
impl Log { async fn run(mut self, mut inbox: Inbox) -> Result<Infallible, Stopped> { loop { let msg = inbox.recv().await.ok_or(Stopped {})?; self.on(msg); } } }
```

## `loop-turn`

Fails:

```rust
async fn run(inbox: Inbox) -> Result<Infallible, Stopped> { loop { let msg = inbox.recv().await.ok_or(Stopped {})?; log(&msg); handle(msg); } }
```

Passes:

```rust
impl Log { async fn run(mut self, mut inbox: Inbox) -> Result<Infallible, Stopped> { loop { let msg = inbox.recv().await.ok_or(Stopped {})?; self.on(msg); } } }
```

## `matches-form`

Fails:

```rust
fn smuggle(v: Option<Item>, w: Item) -> Label { match v { Some(v) if matches!(v.is_empty() && w.is_empty(), true) => Label::Same, Some(_) => Label::Other, None => Label::None } }
```

Passes:

```rust
fn write(item: Option<Item>) -> Label { match item { Some(item) if matches!(item.kind(), Kind::Write) => Label::Write, Some(_) | None => Label::Other } }
```

## `multi-none-or-chain`

Fails:

```rust
fn span(start: Option<Mark>, end: Option<Mark>) -> Result<Span, SpanError> { if start.is_none() || end.is_none() { Err(SpanError::Open) } else { Span::from_marks(start, end) } }
```

Passes:

```rust
fn span(start: Option<Mark>, end: Option<Mark>) -> Option<Span> { match (start, end) { (Some(start), Some(end)) => Some(Span::new(start, end)), _ => None } }
```

## `range-pattern`

Fails:

```rust
fn float(value: f64) -> Option<f64> { match value { n @ 1.0..=2.0 => Some(n), _ => None } }
```

Passes:

```rust
fn unsigned(attempts: u8) -> AttemptState { match attempts { 0 => AttemptState::Fresh, 1..=3 => AttemptState::Retrying, 4.. => AttemptState::Exhausted } }
```

## `slice-rest`

Fails:

```rust
fn bound_tuple_rest(value: External) -> External { match value { (first, tail @ ..) => first } }
```

Passes:

```rust
fn tuple(value: (u8, u8, u8)) -> u8 { let (first, ..) = value; first }
```

## `ternary-none-comparison`

Fails:

```rust
fn label(name: Option<Name>) -> Label { if name.is_none() { Label::Anonymous } else { Label::Known } }
```

Passes:

```rust
fn label(name: Option<Name>) -> Label { match name { Some(name) => Label::Named(name), None => Label::Anonymous } }
```

## `verbose-none-default`

Fails:

```rust
fn port(mut given: Option<Port>) -> Option<Port> { if given.is_none() { given = Some(Port::DEFAULT); } given }
```

Passes:

```rust
fn port(given: Option<Port>) -> Port { given.unwrap_or(Port::DEFAULT) }
```

## `async-block`

Fails:

```rust
fn events(rx: Inbox) -> Events { stream::unfold(rx, |rx| async move { next(rx).await }) }
```

Passes:

```rust
fn start(rx: Inbox) { let _ = tokio::spawn(async move { work(rx).await }); }
```

## `closure`

Fails:

```rust
fn on_open(tx: Sender) -> Callback { Closure::new(move |event| { let _ = tx.send(Msg::Open(event)); }) }
```

Passes:

```rust
fn drained(receiver: Receiver) -> Option<Event> { std::iter::from_fn(|| receiver.try_recv().ok()).find_map(|event| event.ready()) }
```

## `closure-block`

Fails:

```rust
fn names(hosts: &[Host]) -> Vec<Name> { hosts.iter().map(|host| { let name = host.name(); name.trim() }).collect() }
```

Passes:

```rust
fn names(hosts: &[Host]) -> Vec<Name> { hosts.iter().map(|host| host.name()).collect() }
```

## `closure-method`

Fails:

```rust
async fn arm(link: Link, state: LinkState) { link.update(|s| s.state = state).await; }
```

Passes:

```rust
fn last_seen(events: &[Event], seq: HostSeq) -> Option<&Event> { events.iter().rfind(|e| e.seq == seq) }
```

## `closure-param`

Fails:

```rust
fn inline_typed(values: Vec<String>) -> Vec<Row> { values.into_iter().map(|value: String| Row { value }).collect() }
```

Passes:

```rust
fn typed_parameter(value: &str) -> Row { let row = |value: &str| Row { value: String::from(value) }; row(value) }
```

## `construct-expr-closure-async`

Fails:

```rust
fn tasks(urls: Vec<Url>) -> Tasks { urls.into_iter().map(async |url| fetch(url).await).collect() }
```

Passes:

```rust
fn tasks(urls: Vec<Url>) -> Tasks { urls.into_iter().map(fetch).collect() }
```

## `construct-expr-closure-static`

Fails:

```rust
fn counter() -> Counter { Counter::from(static || { yield 1; }) }
```

Passes:

```rust
fn names(hosts: &[Host]) -> Vec<Name> { hosts.iter().map(|host| host.name()).collect() }
```

## `construct-expr-unsafe`

Fails:

```rust
const fn unsafe_body(value: u8) -> u8 { unsafe { unsafe_function(value) } }
```

Passes:

```rust
const fn code(mode: Mode) -> Code { match mode { Mode::Active => Code::new(7), Mode::Idle => Code::new(0) } }
```

## `construct-item-fn-extern`

Fails:

```rust
extern "C" fn callback(value: u8) -> u8 { value }
```

Passes:

```rust
fn plain(value: u8) -> u8 { value }
```

## `construct-item-fn-receiver-typed`

Fails:

```rust
impl Task { fn run(self: Box<Self>) -> Done { Done::from(self) } }
```

Passes:

```rust
impl Code { const fn value(&self) -> u8 { self.0 } }
```

## `construct-item-fn-unsafe`

Fails:

```rust
const unsafe fn unsafe_function(value: u8) -> u8 { value }
```

Passes:

```rust
const fn code(mode: Mode) -> Code { Code::new(mode) }
```

## `construct-item-fn-variadic`

Fails:

```rust
unsafe extern "C" fn print(format: Text, ...) -> Count { count(format) }
```

Passes:

```rust
fn sum(values: &[u8]) -> Option<u8> { values.iter().copied().reduce(u8::wrapping_add) }
```

## `construct-item-macro-rules`

Fails:

```rust
macro_rules! double { ($x:expr) => { $x * 2 }; }
```

Passes:

```rust
fn double(value: u8) -> Option<u8> { value.checked_mul(2) }
```

## `construct-macro`

Fails:

```rust
const fn panic_instead_of_error() -> Code { panic!("missing code") }
```

Passes:

```rust
fn row<const N: u16>() { const { assert!(N <= 7); } }
```

## `fn-lines`

Fails:

```rust
fn forty_one(input: Input) -> Output {
    let step_0 = input.step(0);
    let step_1 = input.step(1);
    let step_2 = input.step(2);
    let step_3 = input.step(3);
    let step_4 = input.step(4);
    let step_5 = input.step(5);
    let step_6 = input.step(6);
    let step_7 = input.step(7);
    let step_8 = input.step(8);
    let step_9 = input.step(9);
    let step_10 = input.step(10);
    let step_11 = input.step(11);
    let step_12 = input.step(12);
    let step_13 = input.step(13);
    let step_14 = input.step(14);
    let step_15 = input.step(15);
    let step_16 = input.step(16);
    let step_17 = input.step(17);
    let step_18 = input.step(18);
    let step_19 = input.step(19);
    let step_20 = input.step(20);
    let step_21 = input.step(21);
    let step_22 = input.step(22);
    let step_23 = input.step(23);
    let step_24 = input.step(24);
    let step_25 = input.step(25);
    let step_26 = input.step(26);
    let step_27 = input.step(27);
    let step_28 = input.step(28);
    let step_29 = input.step(29);
    let step_30 = input.step(30);
    let step_31 = input.step(31);
    let step_32 = input.step(32);
    let step_33 = input.step(33);
    let step_34 = input.step(34);
    let step_35 = input.step(35);
    let step_36 = input.step(36);
    let step_37 = input.step(37);
    Output::from(input)
}
```

Passes:

```rust
fn forty(input: Input) -> Output {
    let step_0 = input.step(0);
    let step_1 = input.step(1);
    let step_2 = input.step(2);
    let step_3 = input.step(3);
    let step_4 = input.step(4);
    let step_5 = input.step(5);
    let step_6 = input.step(6);
    let step_7 = input.step(7);
    let step_8 = input.step(8);
    let step_9 = input.step(9);
    let step_10 = input.step(10);
    let step_11 = input.step(11);
    let step_12 = input.step(12);
    let step_13 = input.step(13);
    let step_14 = input.step(14);
    let step_15 = input.step(15);
    let step_16 = input.step(16);
    let step_17 = input.step(17);
    let step_18 = input.step(18);
    let step_19 = input.step(19);
    let step_20 = input.step(20);
    let step_21 = input.step(21);
    let step_22 = input.step(22);
    let step_23 = input.step(23);
    let step_24 = input.step(24);
    let step_25 = input.step(25);
    let step_26 = input.step(26);
    let step_27 = input.step(27);
    let step_28 = input.step(28);
    let step_29 = input.step(29);
    let step_30 = input.step(30);
    let step_31 = input.step(31);
    let step_32 = input.step(32);
    let step_33 = input.step(33);
    let step_34 = input.step(34);
    let step_35 = input.step(35);
    let step_36 = input.step(36);
    Output::from(input)
}
```

## `optional-param-self-getter-fallback`

Fails:

```rust
impl Lane { fn padded(&self, width: Option<Width>) -> Width { match width { Some(width) => width, None => self.width() } } }
```

Passes:

```rust
impl Lane { fn width(&self) -> Width { self.width } fn padded(&self, width: Width) -> Width { width.padded() } }
```

## `tokio-main`

Fails:

```rust
#[tokio::main]
async fn start() {}
```

Passes:

```rust
#[tokio::main]
async fn main() {}
```

## `array-type`

Fails:

```rust
struct Computed { values: [u8; 1 + 1] }
```

Passes:

```rust
struct Key([u8; 32]);
```

## `bool-position`

Fails:

```rust
const CLOSED: bool = false;
```

Passes:

```rust
fn is_live(session: &Session) -> bool { matches!(session.live, Live::On) }
```

## `bounded-value-recheck`

Fails:

```rust
type Number = Bounded<u8, 0, 7>; fn wrap(n: Number) -> Option<Wrapper> { Number::new(n.get()).map(Wrapper) }
```

Passes:

```rust
type Small = Bounded<u8, 0, 7>; type Large = Bounded<u8, 0, 15>; fn narrow(n: Large) -> Option<Small> { Small::new(n.get()) }
```

## `checked-variant`

Fails:

```rust
#[derive(Deserialize)] struct Frame(u8); #[derive(Deserialize)] enum Fade { Dark(Frame) } impl Fade { fn dark(n: u8) -> Option<Self> { if n <= 13 { Some(Self::Dark(Frame(n))) } else { None } } }
```

Passes:

```rust
#[derive(Deserialize)] struct Frame(Bounded); #[derive(Deserialize)] enum Fade { Dark(Frame) } impl Fade { fn dark(n: u8) -> Option<Self> { Frame::new(n).map(Self::Dark) } }
```

## `choose-unit`

Fails:

```rust
impl Balance {
    fn credit(&mut self, amount: u16) -> Option<()> {
        self.total = self.total.checked_add(amount)?;
        Some(())
    }
}
```

Passes:

```rust
impl Balance {
    fn credit(&mut self, amount: u16) -> Result<(), Fault> {
        let next = self.total.checked_add(amount).ok_or(Fault::Overflow)?;
        self.total = next;
        Ok(())
    }
}
```

## `construct-derive`

Fails:

```rust
#[derive(Debug, clap::Parser)] struct Args { port: u16 }
```

Passes:

```rust
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)] struct Seq(u64);
```

## `construct-expr-cast`

Fails:

```rust
fn narrow(value: u32) -> u8 { value as u8 }
```

Passes:

```rust
fn widen(value: u8) -> u32 { u32::from(value) }
```

## `construct-expr-path-qualified`

Fails:

```rust
fn name(code: &Code) -> String { <Code as ToString>::to_string(code) }
```

Passes:

```rust
fn make() -> Vec<u8> { Vec::new() }
```

## `construct-expr-raw-addr`

Fails:

```rust
fn address(value: &Code) -> Address { Address::from(&raw const value.0) }
```

Passes:

```rust
fn borrow(value: &Code) -> &u8 { &value.0 }
```

## `construct-expr-unary-deref`

Fails:

```rust
fn first(port: &u16) -> u16 { *port }
```

Passes:

```rust
fn neg(value: i8) -> Option<i8> { value.checked_neg() }
```

## `construct-generics-assoc-binding`

Fails:

```rust
fn total(values: impl Iterator<Item = u8>) -> u8 { values.fold(0, u8::wrapping_add) }
```

Passes:

```rust
fn ports(first: u16, last: u16) -> RangeInclusive<u16> { RangeInclusive::new(first, last) }
```

## `construct-generics-const-arg`

Fails:

```rust
fn fast() { tune::<true>(); }
```

Passes:

```rust
fn make() -> Vec<u8> { Vec::<u8>::new() }
```

## `construct-generics-const-param`

Fails:

```rust
fn tune<const N: u8>() -> u8 { if N > 2 { 4 } else { 7 } }
```

Passes:

```rust
struct Buffer<const N: usize> { bytes: [u8; N] }
```

## `construct-generics-hrtb`

Fails:

```rust
fn apply<F: for<'a> Fn(&'a u8) -> u8>(step: F) -> u8 { step(&1) }
```

Passes:

```rust
fn apply(step: impl Fn(&u8) -> u8) -> u8 { step(&1) }
```

## `construct-generics-where`

Fails:

```rust
fn show<T>(value: T) -> String where T: Display { value.to_string() }
```

Passes:

```rust
fn first<T>(values: Vec<T>) -> Option<T> { values.into_iter().next() }
```

## `construct-item-enum-discriminant`

Fails:

```rust
enum Mode { Active = 7, Idle = 0 }
```

Passes:

```rust
enum Mode { Active, Idle }
```

## `construct-item-impl-type`

Fails:

```rust
impl Iterator for Ports { type Item = u16; fn next(&mut self) -> Option<u16> { self.inner.next() } }
```

Passes:

```rust
impl Code { const fn new(value: u8) -> Self { Self(value) } }
```

## `construct-item-impl-unsafe`

Fails:

```rust
unsafe impl Send for Handle {}
```

Passes:

```rust
impl Code { const fn new(value: u8) -> Self { Self(value) } }
```

## `construct-item-struct-tuple`

Fails:

```rust
struct Pair(u8, u16);
```

Passes:

```rust
struct Code(u8);
```

## `construct-item-struct-unit`

Fails:

```rust
struct Marker;
```

Passes:

```rust
pub(crate) struct Add {}
```

## `construct-item-trait`

Fails:

```rust
trait Area { fn area(&self) -> u64; }
```

Passes:

```rust
impl Display for Code { fn fmt(&self, f: &mut Formatter) -> fmt::Result { write!(f, "{}", self.0) } }
```

## `construct-item-type`

Fails:

```rust
type SpriteSet = Bounded<u8, 0, LAST_SET>;
type TileSet = Bounded<u8, 0, LAST_SET>;
```

Passes:

```rust
struct SpriteSet(Bounded<u8, 0, LAST_SET>);
struct TileSet(Bounded<u8, 0, LAST_SET>);
```

## `construct-item-union`

Fails:

```rust
union Value { byte: u8, word: u16 }
```

Passes:

```rust
enum Value { Byte(u8), Word(u16) }
```

## `construct-type-fn-ptr`

Fails:

```rust
fn apply(values: &[u8], step: fn(u8) -> u8) -> Vec<u8> { values.iter().copied().map(step).collect() }
```

Passes:

```rust
fn apply(values: &[u8], step: impl Fn(u8) -> u8) -> Vec<u8> { values.iter().copied().map(step).collect() }
```

## `construct-type-impl-trait-ret`

Fails:

```rust
fn ports(first: u16, last: u16) -> impl Iterator<Item = u16> { RangeInclusive::new(first, last) }
```

Passes:

```rust
async fn ask(build: impl FnOnce(Reply) -> Request) -> Answer { send(build).await }
```

## `construct-type-infer`

Fails:

```rust
fn names(hosts: &[Host]) -> Vec<Name> { let names: Vec<_> = hosts.iter().map(Host::name).collect(); names }
```

Passes:

```rust
fn names(hosts: &[Host]) -> Vec<Name> { let names: Vec<Name> = hosts.iter().map(Host::name).collect(); names }
```

## `construct-type-path-qualified`

Fails:

```rust
fn first(ports: Ports) -> Option<<Ports as IntoIterator>::Item> { ports.into_iter().next() }
```

Passes:

```rust
fn first(ports: Ports) -> Option<u16> { ports.into_iter().next() }
```

## `construct-type-ptr`

Fails:

```rust
struct Handle { raw: *const u8 }
```

Passes:

```rust
fn borrow(value: &Code) -> &u8 { &value.0 }
```

## `dyn`

Fails:

```rust
struct Listeners { on_open: Box<dyn Fn(Event)> }
```

Passes:

```rust
struct Listeners { on_open: Listener }
```

## `field-position`

Fails:

```rust
impl Mark { fn after(self, other: Mark) -> Ordering { self.0.cmp(&other.0) } }
```

Passes:

```rust
fn fresh(seen: Seq, head: Seq) -> Freshness { match seen.cmp(&head) { Ordering::Less => Freshness::Behind, Ordering::Equal | Ordering::Greater => Freshness::Current } }
```

## `impl-trait`

Fails:

```rust
impl Display for Guard { fn fmt(&self, f: &mut Formatter) -> fmt::Result { f.write_str("guard") } }
```

Passes:

```rust
impl Drop for Guard { fn drop(&mut self) { let _ = self.child.start_kill(); } }
```

## `impl-trait-arg`

Fails:

```rust
impl Handle { async fn ask<T>(&self, build: impl FnOnce(oneshot::Sender<T>) -> Msg) -> Result<T, Stopped> { self.send(build).await } }
```

Passes:

```rust
impl Handle { pub async fn head(&self) -> Result<HostSeq, Stopped> { self.ask(|reply| Msg::Head { reply }).await } }
```

## `integer-wrapper-range`

Fails:

```rust
#[derive(Deserialize)]
#[serde(transparent)]
struct SpriteSet(u8);

impl SpriteSet {
    fn new(n: u8) -> Option<Self> {
        if n <= LAST_SET { Some(Self(n)) } else { None }
    }
}
```

Passes:

```rust
#[derive(Deserialize)]
#[serde(transparent)]
struct SpriteSet(Bounded<u8, 0, LAST_SET>);

impl SpriteSet {
    fn new(n: u8) -> Option<Self> {
        Bounded::<u8, 0, LAST_SET>::new(n).map(Self)
    }
}
```

## `lifetime`

Fails:

```rust
fn show<'_name>(f: &mut fmt::Formatter<'_name>) -> fmt::Result { f.write_str("guard") }
```

Passes:

```rust
impl<'de> Deserialize<'de> for Seq { fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Seq, D::Error> { u64::deserialize(d).map(Seq) } }
```

## `lifetime-param`

Fails:

```rust
fn first<'a>(name: &'a str) -> &'a str { name }
```

Passes:

```rust
impl<'de> Deserialize<'de> for Seq { fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Seq, D::Error> { u64::deserialize(d).map(Seq) } }
```

## `optional-fields-exclusive`

Fails:

```rust
fn read(s: State) { match (&s.first, &s.second) { (Some(a), None) => left(a), (None, Some(b)) => right(b), (None, None) => empty(), (Some(_), Some(_)) => panic!() } }
```

Passes:

```rust
fn read(s: State) { match (&s.first, &s.second) { (Some(a), None) => left(a), (None, Some(b)) => right(b), (None, None) => empty(), (Some(_), Some(_)) => return Err(Invalid) } }
```

## `optional-fields-together`

Fails:

```rust
fn read(s: State) { match (&s.first, &s.second) { (Some(a), Some(b)) => use_pair(a,b), (None, None) => empty(), _ => panic!() } }
```

Passes:

```rust
fn read(s: State) { match (&s.first, &s.second) { (Some(a), Some(b)) => use_pair(a,b), (None, None) => empty(), _ => return Err(Invalid) } }
```

## `ord-host`

Fails:

```rust
#[derive(PartialEq, Eq, PartialOrd, Ord)] enum Phase { Early, Late }
```

Passes:

```rust
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)] pub struct Seq(u64);
```

## `serde-bool-wire`

Fails:

```rust
#[derive(Clone, Copy, Serialize, Deserialize)] #[serde(from = "bool", into = "bool")] enum RoomMarkFlag { Clear, Set } crate::stored_choice!(RoomMarkFlag, false => Clear, true => Set);
```

Passes:

```rust
#[derive(Clone, Copy, serde::Serialize, serde::Deserialize)] enum RoomMarkFlag { Clear, Set }
```

## `serde-default`

Fails:

```rust
#[derive(Deserialize)] #[serde(default)] struct Container { field: String }
```

Passes:

```rust
#[derive(Debug, Serialize, Deserialize)] pub struct ModelRow { #[serde(default)] hidden: bool, #[serde(default, skip_serializing_if = "Option::is_none")] effort: Option<String> }
```

## `serde-keys`

Fails:

```rust
#[derive(Deserialize)] #[serde(deny_unknown_fields, flatten)] struct File { count: usize }
```

Passes:

```rust
#[derive(Serialize, Deserialize)] #[serde(tag = "type", rename_all = "snake_case")] enum Frame { Hello { host: String } }
```

## `serde-other`

Fails:

```rust
#[derive(Deserialize)] enum UntaggedByDefault { Known, #[serde(other)] Other }
```

Passes:

```rust
#[derive(Debug, Serialize, Deserialize)] #[serde(tag = "kind")] pub enum Event { Open, #[serde(other)] Other }
```

## `slice`

Fails:

```rust
struct Packet { bytes: Box<[u8]> }
```

Passes:

```rust
const ALPN: &[u8] = b"conductor/1";
```

## `struct-update`

Fails:

```rust
fn rename(host: Host, name: String) -> Host { Host { name, ..{ host } } }
```

Passes:

```rust
fn rename(host: Host, name: String) -> Host { Host { name, ..host } }
```

## `try-from-fallback`

Fails:

```rust
fn index(id: u64) -> usize { ((usize::try_from(id))).unwrap_or(0) }
```

Passes:

```rust
fn display(n: u32) -> Result<u8, TryFromIntError> { u8::try_from(n.min(100)) }
```

## `tuple-ours`

Fails:

```rust
fn held(rows: &[Row]) { let values: Vec<_> = rows.iter().map(|row| (row.phase, row.hold)).collect(); }
```

Passes:

```rust
struct HeldDoor { phase: Phase, hold: Frames } fn held(rows: &[Row]) -> Vec<HeldDoor> { rows.iter().map(|row| HeldDoor { phase: row.phase, hold: row.hold }).collect() }
```

## `type-param`

Fails:

```rust
fn copy<T: Clone>(value: &T) -> T { value.clone() }
```

Passes:

```rust
pub struct Tagged<T> { value: T }
```

## `unit-type`

Fails:

```rust
fn wait(done: ()) -> Signal { Signal::new(done) }
```

Passes:

```rust
fn ready(done: oneshot::Sender<()>) -> Result<(), Lost> { done.send(()).map_err(Lost::from_unit) }
```

## `unit-value`

Fails:

```rust
enum Done { Now(Signal) } fn finish() -> Done { Done::Now(()) }
```

Passes:

```rust
fn ready(tx: oneshot::Sender<()>) -> Result<(), Lost> { tx.send(()).map_err(Lost::from_unit)?; Ok(()) }
```

## `construct-expr-try-block`

Fails:

```rust
fn parse(text: &str) -> Result<Port, Bad> { let parsed: Result<u16, Bad> = try { text.parse()? }; parsed.map(Port) }
```

Passes:

```rust
fn parse(text: &str) -> Result<Port, Bad> { let port = text.parse()?; Ok(Port(port)) }
```

## `construct-type-never`

Fails:

```rust
fn stop(reason: Reason) -> ! { exit(reason) }
```

Passes:

```rust
fn stop(reason: Reason) -> Result<Done, Stopped> { Err(Stopped(reason)) }
```

## `error-message`

Fails:

```rust
#[derive(Debug, thiserror::Error)] enum LoadError { #[error(transparent)] Io(std::io::Error) }
```

Passes:

```rust
#[derive(Debug, thiserror::Error)] enum LoadError { #[error("reading {0}")] Read(String) }
```

## `file-read-error`

Fails:

```rust
fn load(path: &Path) { let image = std::fs::read(path).ok()?; }
```

Passes:

```rust
fn load(path: &Path) { let image = std::fs::read(path)?; }
```

## `lbyl-isfile-before-open`

Fails:

```rust
fn load(path: &Path) -> Result<String, Error> { if path.is_file() { fs::read_to_string(path) } else { Ok(String::new()) } }
```

Passes:

```rust
fn load(path: &Path) -> Result<Config, LoadError> { match fs::read_to_string(path) { Ok(text) => Config::parse(&text), Err(error) if error.kind() == ErrorKind::NotFound => Ok(Config::EMPTY), Err(error) => Err(LoadError::Read(error)) } }
```

## `parse-and-fallback-exception`

Fails:

```rust
fn port(text: &str) -> u16 { text.parse().unwrap_or(DEFAULT_PORT) }
```

Passes:

```rust
fn port(text: &str) -> Result<Port, ConfigError> { text.parse::<u16>().map(Port).map_err(ConfigError::Port) }
```

## `required-fixture`

Fails:

```rust
#[test] fn required() { let Ok(bytes) = std::fs::read(path) else { return }; }
```

Passes:

```rust
#[test] fn play() { let Some(event) = next() else { return }; } fn next() -> Option<Event> { None }
```

## `sentinel-fallback-function`

Fails:

```rust
fn config(path: &Path) -> Option<Config> { match read(path) { Ok(config) => Some(config), Err(_) => None } }
```

Passes:

```rust
fn config(path: &Path) -> Result<Config, ReadError> { read(path) }
```

## `source-field`

Fails:

```rust
struct NotError { #[source] cause: External }
```

Passes:

```rust
#[derive(Debug, thiserror::Error)] pub enum LoadError { #[error("loading {path}")] Io { path: String, #[source] cause: std::io::Error } }
```

## `thiserror-host`

Fails:

```rust
#[derive(Debug, thiserror::Error)] enum Outcome { #[error("done")] Done }
```

Passes:

```rust
#[derive(Debug, thiserror::Error)] enum Lost { #[error("the peer closed")] Closed } fn wait() -> Result<u8, Lost> { Err(Lost::Closed) }
```

## `construct-item-extern-crate`

Fails:

```rust
extern crate alloc;
```

Passes:

```rust
use std::ops::BitXor;
```

## `construct-item-use-glob`

Fails:

```rust
use std::io::prelude::*;
```

Passes:

```rust
use std::ops::RangeInclusive;
```

## `construct-item-use-rename`

Fails:

```rust
use std::fmt::Result as FmtResult;
```

Passes:

```rust
use std::ops::BitXor;
```

## `receiver-import`

Fails:

```rust
use std::iter::from_fn as construct;
```

Passes:

```rust
use std::iter;
```

## `construct-expr-gen`

Fails:

```rust
fn ports() -> Ports { Ports::from(gen { yield 1; }) }
```

Passes:

```rust
fn ports(first: u16, last: u16) -> Vec<u16> { RangeInclusive::new(first, last).collect() }
```

## `construct-expr-index`

Fails:

```rust
fn spelled(bytes: &[u8]) -> Head { Head::read(&bytes[1..=2]) }
```

Passes:

```rust
fn spelled(bytes: &[u8]) -> Head { Head::read(bytes.get(1..=2)) }
```

## `construct-expr-yield`

Fails:

```rust
fn ports() -> Ports { let counter = #[coroutine] || { yield 1; }; Ports::from(counter) }
```

Passes:

```rust
fn ports(first: u16, last: u16) -> Vec<u16> { RangeInclusive::new(first, last).collect() }
```

## `count`

Fails:

```rust
fn counted(events: &[Event]) -> usize { events.iter().filter_map(|e| match e.kind { Kind::TurnFinished => Some(()), _ => None }).count() }
```

Passes:

```rust
fn finished(events: &[Event]) -> usize { events.iter().filter(|e| matches!(e.kind, Kind::TurnFinished)).count() }
```

## `dict-get-empty-string-default`

Fails:

```rust
fn greet(names: &Names, id: Id) -> &str { names.get(&id).map(String::as_str).unwrap_or("") }
```

Passes:

```rust
fn greet(names: &Names, id: Id) -> Greeting { match names.get(&id) { Some(name) => Greeting::Named(name.clone()), None => Greeting::Anonymous } }
```

## `receiver-drain`

Fails:

```rust
fn stored(events: &mut External) -> External { let generator = std::iter::from_fn(|| events.try_recv().ok()); generator.find_map(|event| Some(event)) }
```

Passes:

```rust
fn immediate(events: &mut tokio::sync::mpsc::Receiver<Event>) -> Option<Event> { std::iter::from_fn(|| events.try_recv().ok()).find_map(|event| Some(event)) }
```

## `receiver-value`

Fails:

```rust
fn aliased_function(events: &mut External) -> External { let construct = std::iter::from_fn; construct(|| events.try_recv().ok()).find_map(|event| Some(event)) }
```

Passes:

```rust
fn immediate(events: &mut tokio::sync::mpsc::Receiver<Event>) -> Option<Event> { std::iter::from_fn(|| events.try_recv().ok()).find_map(|event| Some(event)) }
```

## `repeat`

Fails:

```rust
fn buffer(fill: u8) -> [u8; 16] { [fill; 16] }
```

Passes:

```rust
fn buffer() -> [u8; 16] { [0u8; 16] }
```

## `repeated-dict-key-assignment`

Fails:

```rust
impl Store { fn record(&mut self, first: Row, second: Row) { let _ = self.rows.insert(first.key, first.value); let _ = self.rows.insert(second.key, second.value); } }
```

Passes:

```rust
fn index(rows: &[Row]) -> BTreeMap<Key, Value> { rows.iter().map(|row| (row.key, row.value)).collect() }
```

## `repeated-function-or-chain`

Fails:

```rust
fn has_expired_items() -> bool { is_expired(load(A)) || is_expired(load(B)) || is_expired(load(C)) || is_expired(load(D)) }
```

Passes:

```rust
fn has_expired_items() -> bool { [A, B, C, D].into_iter().map(load).any(is_expired) }
```

## `tokenizer-char-append-branch`

Fails:

```rust
impl Lexer { fn shift(&mut self, token: Token) { self.tokens.push(token); self.pos += 1; } }
```

Passes:

```rust
fn lex(source: &str) -> Vec<Token> { source.chars().map(Token::of).collect() }
```

## `unnecessary-list-call`

Fails:

```rust
fn report(entries: &[Entry]) { for entry in entries.iter().filter(|entry| entry.is_error()).collect::<Vec<&Entry>>() { log(entry); } }
```

Passes:

```rust
fn report(entries: &[Entry]) { for entry in entries.iter().filter(|entry| entry.is_error()) { log(entry); } }
```

## `update-if-present-dict`

Fails:

```rust
fn fill(fields: &mut BTreeMap<Key, Value>, name: Option<Value>, port: Option<Value>) { if let Some(name) = name { let _ = fields.insert(Key::Name, name); } if let Some(port) = port { let _ = fields.insert(Key::Port, port); } }
```

Passes:

```rust
fn fields(name: Option<Name>, port: Option<Port>) -> Fields { Fields { name, port } }
```

## `verbose-dict-update`

Fails:

```rust
fn fill(rows: &[Row], index: &mut BTreeMap<Key, Value>) { for row in rows { let _ = index.insert(row.key, row.value); } }
```

Passes:

```rust
fn index(rows: &[Row]) -> BTreeMap<Key, Value> { rows.iter().filter(|row| row.live).map(|row| (row.key, row.value)).collect() }
```

## `zip-pairs-by-position`

Fails:

```rust
fn f(xs: &[u8], ys: &[u8]) { for (x, y) in xs.iter().zip(ys) { g(x, y); } }
```

Passes:

```rust
fn f(points: &[Point]) { for p in points { g(p.x, p.y); } }
```

## `manual-float-dot-check`

Fails:

```rust
fn number(text: &str) -> Result<Number, NumberError> { if text.contains('.') { text.parse::<f64>().map(Number::Float).map_err(NumberError::Float) } else { text.parse::<i64>().map(Number::Int).map_err(NumberError::Int) } }
```

Passes:

```rust
fn amount(text: &str) -> Result<f64, ParseFloatError> { text.parse::<f64>() }
```

## `manual-removeprefix-replace`

Fails:

```rust
fn bare(line: &str) -> String { if line.starts_with(MARK) { line.replace(MARK, "") } else { line.to_owned() } }
```

Passes:

```rust
fn bare(line: &str) -> &str { match line.strip_prefix(MARK) { Some(rest) => rest, None => line } }
```

## `oswalk-relpath-sep-replace`

Fails:

```rust
fn key(path: &Path, root: &Path) -> Option<String> { path.strip_prefix(root).ok().map(|rel| rel.to_string_lossy().replace(MAIN_SEPARATOR, "/")) }
```

Passes:

```rust
fn key(path: &Path, root: &Path) -> Result<PathBuf, StripPrefixError> { path.strip_prefix(root).map(Path::to_path_buf) }
```

## `redundant-blank-check`

Fails:

```rust
fn blank(line: &str) -> Blank { if line.is_empty() || line.trim().is_empty() { Blank::Yes } else { Blank::No } }
```

Passes:

```rust
fn blank(line: &str) -> Blank { if line.trim().is_empty() { Blank::Yes } else { Blank::No } }
```

## `static-str`

Fails:

```rust
struct Row { marker: &'static str, name: &'static str }
const DEVICES: &[Row] = &[Row { marker: "iPhone", name: "iPhone" }];
fn extra() -> Row { Row { marker: "Mac", name: "Mac" } }
```

Passes:

```rust
struct Row { marker: &'static str, name: &'static str }
const DEVICES: &[Row] = &[Row { marker: "iPhone", name: "iPhone" }, Row { marker: "Linux", name: "Linux" }];
pub(crate) fn device_name(user_agent: &str) -> ClientName {
    let name = DEVICES.iter().find(|row| user_agent.contains(row.marker)).map_or("Browser", |row| row.name);
    ClientName(String::from(name))
}
```

## `verbose-string-concat-str`

Fails:

```rust
fn address(host: Host, port: Port) -> String { host.to_string() + &port.to_string() }
```

Passes:

```rust
fn address(host: Host, port: Port) -> String { format!("{host}{port}") }
```

## `verbose-string-literal-plus-str`

Fails:

```rust
fn label(port: Port) -> String { "port ".to_string() + &port.to_string() }
```

Passes:

```rust
fn label(port: Port) -> String { format!("port {port}") }
```

## `verbose-type-conversion-chain`

Fails:

```rust
fn width(count: u32) -> Result<u64, ParseIntError> { count.to_string().parse::<u64>() }
```

Passes:

```rust
fn width(count: u32) -> u64 { u64::from(count) }
```

## `wrapper-isvalid-oneliner`

Fails:

```rust
fn is_valid_name(text: &str) -> bool { NAME.is_match(text) }
```

Passes:

```rust
fn is_valid_name(text: &str) -> bool { !text.is_empty() && text.len() < LIMIT }
```

## `starts-own-program`

Fails:

```rust
#[test]
fn the_cli_runs() {
    let done = Command::new(env!("CARGO_BIN_EXE_tool")).arg("run").output();
    assert_eq!(done.map(|out| out.status.success()).ok(), Some(true));
}
```

Passes:

```rust
pub fn relaunch() -> std::io::Result<std::process::ExitStatus> {
    Command::new(env!("CARGO_BIN_EXE_tool")).status()
}
```

## `tokio-test`

Fails:

```rust
#[tokio::test(flavor = "multi_thread")]
async fn replays() { assert_eq!(replay().await, Some(3)); }
```

Passes:

```rust
#[tokio::test]
async fn adds() { assert_eq!(1, 1); }
```

## `cfg-host`

Fails:

```rust
fn send(frame: Frame) -> Result<(), Lost> { #[cfg(unix)] let socket = frame.socket(); Ok(()) }
```

Passes:

```rust
#![cfg(unix)] fn replay() {}
```

## `cfg-pair`

Fails:

```rust
#[cfg(unix)] fn socket() -> Socket { Socket::Unix } #[cfg(not(unix))] fn listen() -> Socket { Socket::Tcp }
```

Passes:

```rust
#[cfg(unix)] fn socket() -> Socket { Socket::Unix } #[cfg(not(unix))] fn socket() -> Socket { Socket::Tcp }
```

## `cfg-predicate`

Fails:

```rust
#[cfg(feature = "tls")] mod tls;
```

Passes:

```rust
#[cfg(test)] mod tests { #[test] fn reads() {} }
```

## `construct-attribute`

Fails:

```rust
#[test] #[ignore] fn run() {}
```

Passes:

```rust
#[test] #[ignore = "requires input"] fn run() {}
```

## `construct-item-foreign-mod`

Fails:

```rust
extern "C" { fn abs(input: i32) -> i32; }
```

Passes:

```rust
mod ports { pub(crate) fn first() -> u16 { 1 } }
```

## `env`

Fails:

```rust
const HOME: &str = env!("HOME");
```

Passes:

```rust
const VERSION: &str = env!("CARGO_PKG_VERSION");
```

## `include-str`

Fails:

```rust
fn embedded() -> External { include_str!("pins.toml") }
```

Passes:

```rust
pub const PINS: &str = include_str!("pins.toml");
```

## `pub-field-private-struct`

Fails:

```rust
struct Point { pub x: i32 }
```

Passes:

```rust
struct Point { x: i32 }
```

## `vis-crate`

Fails:

```rust
pub(super) fn shared() {}
```

Passes:

```rust
pub(crate) fn shared() {}
```

## `core-no-async`

Fails:

```rust
async fn load(key: Key) -> Value { fetch(key) }
```

Passes:

```rust
fn total(prices: &[u32]) -> u32 { prices.iter().sum() }
```
