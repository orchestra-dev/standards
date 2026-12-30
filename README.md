# Standards

Standards checks Python, Rust and TypeScript projects. A pure core describes the work and a thin shell runs it. Read the [principles](PRINCIPLES.md) and [glossary](GLOSSARY.md) for the design.

## Install

Use [uv](https://docs.astral.sh/uv/) to add `checks` and each language package as Git dependencies from the same Standards revision. Set their `subdirectory` values to `checks` and `packages/python`, `packages/rust` or `packages/typescript`. Pin std and Librarian as in the [installation example](docs/installation.md). Declare parts in `checks.toml`, run `uv lock` and commit the lockfile.

## Running

For Standards pull requests, test the changed behavior locally and leave the full run to the [merge queue](docs/outcome-retention.md). For a standalone full run, use these commands at the project root.

```bash
uv run --locked checks run
uv run --locked checks verify
```

Use `checks run --static [PART...]` for fast checks and `checks fix [PART...]` to apply safe fixes. [Configuration and commands](docs/installation.md) covers test inputs, exploration, telemetry and merge queues. See [baselines](docs/baselines.md) and [outcome retention](docs/outcome-retention.md) for verification policy.

The [Python](.agents/skills/standards-python/SKILL.md), [Rust](.agents/skills/standards-rust/SKILL.md) and [TypeScript](.agents/skills/standards-typescript/SKILL.md) skills explain the rules and their remedies. See the [Python review examples](docs/python-design-review.md), [web source examples](docs/python-web-source.md) and [Rust module reports](docs/rust-modules.md).
