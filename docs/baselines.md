# Project baselines

Declare each monitored TOML value in the root `checks.toml`. Paths are relative
to the project. A selector is a list of TOML key segments. Dots and slashes in
quoted TOML keys stay inside the same segment.

```toml
[[baseline]]
path = "tools/ledgers/game_boundary.toml"
select = ["*", "decisions"]
direction = "decrease"

[[baseline]]
path = "scenarios/replay/baseline.toml"
select = ["case", "*", "counts", "null_cuts"]
identity = "id"
direction = "decrease"
```

The optional wildcard selects the contents of a table or array of tables.
Array rows require a unique string in the declared identity field. The check
compares integer values by key or row identity, so reordering rows has no
effect. The value may stay the same or move in the declared direction, either
`decrease` or `increase`. Verification requires each accepted declaration and
value to remain present.

Use `exceptions.toml` for a reviewed change in the other direction. Give the
exact file, resolved key segments, accepted value, and new value.

```toml
[[exception]]
path = "tools/ledgers/game_boundary.toml"
rule = "baseline"
reason = "The approved migration introduces one decision."

[exception.allowance]
key = ["crates/game/src/production/played/passage.rs", "decisions"]
before = 36
after = 37

[exception.allowance.rationale]
document = "docs/LEGACY.md"
row = "a-passages-room-whole-on-one-frame"
```

When supplied, the rationale names a Markdown heading anchor or the first cell
of a Markdown table row in the candidate's committed document. An allowance
already present in the accepted base cannot authorize another change.

`checks verify` compares committed Git trees. Outside GitHub merge-group and
push verification, it uses the candidate commit's first parent. On GitHub it
uses the merge group's accepted base SHA or the push's prior SHA. The checkout
must contain that commit.
