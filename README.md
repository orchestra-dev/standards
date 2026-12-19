# Standards

Shared tool configuration and checks that hold Python, Rust and TypeScript projects to one design: a pure **core** of data and pure functions, and a thin **shell** that performs the effects and calls it. [PRINCIPLES.md](PRINCIPLES.md) says why; [GLOSSARY.md](GLOSSARY.md) defines the terms. A project pins a commit of this repository. [Outcome retention](docs/outcome-retention.md) covers adoption and migration.

## Install

Install [uv](https://docs.astral.sh/uv/) and declare your project's parts in `checks.toml`. Add `checks` and the language distributions your parts use as dev dependencies in `pyproject.toml`. Pin them to the same Standards commit. For a Python project:

```toml
[dependency-groups]
dev = ["checks", "standards-python"]

[tool.uv]
override-dependencies = ["std[shell]"]

[tool.uv.sources]
checks = { git = "https://github.com/orchestra-dev/standards.git", rev = "STANDARDS_REV", subdirectory = "checks" }
standards-python = { git = "https://github.com/orchestra-dev/standards.git", rev = "STANDARDS_REV", subdirectory = "packages/python" }
librarian = { git = "https://github.com/orchestra-dev/librarian.git", rev = "LIBRARIAN_REV" }
std = { git = "https://github.com/orchestra-dev/std.git", rev = "STD_REV" }
```

Use the librarian and std revisions from the selected Standards commit's root `pyproject.toml`. The uv override keeps the whole environment on the selected std revision. For Rust or TypeScript, add `standards-rust` from `packages/rust` or `standards-typescript` from `packages/typescript` with the same Git URL and revision. Run `uv lock` and commit `uv.lock` with your configuration. TypeScript checks install their shared npm tools from the package's shipped lockfile.

## Running

Run the checks from your project's root. The same command prefix applies to `checks mutate [PART...]` and `checks fix [PART...]`.

```bash
uv run --locked checks run [PART...]
uv run --locked checks verify
```

Python's supported versions come from `requires-python`. The check runner uses the interpreter in `.python-version` and the uv version in `[tool.uv].required-version` in `pyproject.toml`. Python tools take their versions from the Standards release's `uv.lock`. Node uses `engines.node` in `packages/typescript/src/standards_typescript/config/tools/package.json`, and npm tools take their versions from the lockfile beside it. The root `checks.toml` declares the versions and installation commands for standalone tools in `[tools]`. A missing or mismatched standalone tool reports its install command during `checks run`.

- A `[[check]]` table in `checks.toml` adds a command for `checks run` to run. Its key reads the folders and files it names: `paths` from the part's folder, `reads` from the repository root, as plain paths like `checks` or `checks.toml`, never globs. A check that names none reads its whole part. A root `specs = "docs"` names the project's specs folder from the repository root, where the Markdown check accepts any Markdown file. A named folder or file Git doesn't track fails the run.
- A `[[part]]` can declare environment inputs for its built-in `test` check. Both `checks run` and `checks verify` require these inputs when they select `test`. `test-env = ["WITNESS_MODE"]` keys the test on the exported value. `test-files = ["ROM_FILE"]` keys the test on the bytes of the named file. `test-trees = ["WITNESS_DIR"]` keys the test on the names and contents within the named directory, including empty directories. Its entries must be regular files or directories. File and directory variables may use absolute paths or paths relative to the part. Delivery and verification can use different mounts with identical contents. Declare a name in `test-env` as well if the test depends on the spelling of the path. Keep fixtures stable while the test runs.
- A check can have several units. For example, the Python test check treats each test function as a unit. Librarian computes a key for each unit from the inputs it reads. When a key changes, `checks run` runs the unit again. It reuses passes for the other keys and pushes the new passes it records. In this repository, run `checks run` on the branch before `gh pr merge <n>`. The merge queue runs `checks verify --reuse-proof` on the proposed merge. An exact queue proof skips unit planning. Otherwise the queue reuses passes for matching keys, runs units that lack evidence and keeps those results local to the runner. A failed unit or a verification error blocks the merge. Ordinary `checks verify` only reads passes.
- Run `checks mutate` in a development job or through cron to measure mutation survivors. It runs for every part by default, or for the parts you name. The Python runner can reuse a kill when the mutation and its killing test still match. Reusing a survivor also requires the full set of tests that could kill it to match. A timeout leaves the unfinished work eligible for retry. Completed functions write a `mutation.survivors` gauge, including zero, to `~/.local/share/telemetry/standards`. Run `tuner collect` to import the readings. Each reading identifies the repository, part, language and function.
- `checks fix` applies each part's formatters and safe lint fixes with their pinned tools and config and names each file it changes. Record the tool outputs a package's tests replay with by running `cd packages/python && uv run --frozen -q python -m tests.record`. Testing rules and end-to-end wiring are covered in the Standards skills. [Python](.agents/skills/standards-python/SKILL.md) · [TypeScript](.agents/skills/standards-typescript/SKILL.md)
