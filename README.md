# Standards

Shared tool configuration and checks that hold Python, Rust and TypeScript projects to one design: a pure **core** of data and pure functions, and a thin **shell** that performs the effects and calls it. [PRINCIPLES.md](PRINCIPLES.md) says why; [GLOSSARY.md](GLOSSARY.md) defines the terms. A project pins a commit of this repository.

Install [uv](https://docs.astral.sh/uv/), declare the project's parts in its `checks.toml`, and run their checks from its root:

```bash
uv run --frozen -q --all-packages --project /path/to/standards/checks python -I -m checks run [PART...]
uv run --frozen -q --all-packages --project /path/to/standards/checks python -I -m checks verify
uv run --frozen -q --all-packages --project /path/to/standards/checks python -I -m checks fix [PART...]
```

A `[[check]]` table in `checks.toml` adds a command for `checks run` to run. Its key reads the folders and files it names: `paths` from the part's folder, `reads` from the repository root, as plain paths like `checks` or `checks.toml`, never globs. A check that names none reads its whole part. A root `specs = "docs"` names the project's specs folder from the repository root, where the Markdown check accepts any Markdown file. A named folder or file Git doesn't track fails the run. `checks run` runs each check that has no pass for its inputs and pushes the passes it records. `checks verify` runs nothing and fails naming each check without a pass. `checks fix` writes the fixes of each part's formatters and safe lint fixes with the pinned tools and config the checks use, and names each file it changed. In this repository, run `checks run` on the branch before `gh pr merge <n>`; the merge queue runs `checks verify`. Record the tool outputs a package's tests replay with:

```bash
cd packages/python && uv run --frozen -q python -m tests.record
```

Tests run each rule in process: they call the rule's function, or pass its failing and passing case through the case runner in `standards_testkit.cases`. A test that starts the whole program fails the `starts-own-program` rule, unless the root `checks.toml` declares its file in an `[[e2e]]` table. Such a file tests only the wiring, with at most 8 starts of the program, and imports its runner from `standards_testkit.end_to_end`.
