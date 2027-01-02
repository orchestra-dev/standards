# Configure and run Standards

## Install from Git

Add the core and the languages your project uses to the dev group in `pyproject.toml`. Use one Standards commit for all of them. A Python project needs these entries.

```toml
[dependency-groups]
dev = ["checks", "standards-python"]

[tool.uv]
override-dependencies = ["std[protobuf,shell,yaml]"]

[tool.uv.sources]
checks = { git = "https://github.com/orchestra-dev/standards.git", rev = "STANDARDS_REV", subdirectory = "checks" }
standards-python = { git = "https://github.com/orchestra-dev/standards.git", rev = "STANDARDS_REV", subdirectory = "packages/python" }
librarian = { git = "https://github.com/orchestra-dev/librarian.git", rev = "LIBRARIAN_REV" }
std = { git = "https://github.com/orchestra-dev/std.git", rev = "STD_REV" }
```

Replace `STANDARDS_REV` with the full commit ID. Copy the Librarian and std revisions from that commit's root `pyproject.toml`. Keep the std extras from the override in that file. Librarian needs protobuf to read indexes and Standards uses YAML for rules. For Rust or TypeScript, use the same Git URL and Standards revision with `standards-rust` from `packages/rust` or `standards-typescript` from `packages/typescript`.

Declare the parts of the project in a root `checks.toml`. A single Python part at the root looks like this.

```toml
[[part]]
language = "python"
path = "."
```

Run `uv lock` and commit `uv.lock` with the configuration. Run the following commands from the project root with `uv run --locked` as the prefix.

## Run and verify

- `checks verify` reads eligible passes and the receipt for the last full run. It checks the commit, Git index, working tree, invocations and declared inputs without running checks. A new run retires the previous receipt, even if the new run fails or covers only part of the project.
- When the merge queue verifies your revision, leave the full run to the queue. If you need local proof and evidence is missing, use `checks run` and verify again. Standards runs every unit that needs fresh execution. Librarian allows reuse only when the runner enforces the declared inputs and the evidence agrees. Current pytest runs always need execution. Each successful full run writes a receipt in the checkout's Git directory.
- `checks run [PART...]` selects parts. `checks run --static [PART...]` selects the fast stage. Neither selection issues a full receipt. A later full run can reuse eligible passes. Mutation has its own command.
- A GitHub merge group runs `checks verify --proof reuse` with read-only access. It checks eligibility again and runs units missing evidence, including every unit that requires fresh execution. [Trusted retention](outcome-retention.md) validates the queue receipt before verification on main.
- A merge group downloads the pinned tools and builds the indexers and dependency indexes again unless main saved them. GitHub shows a cache saved by a merge group only to that group. Save both caches from a push to main and restore them in the queue. Key the folders that `checks.runtime.queue_tools` fills by `checks.toml`. Key `~/.cache/librarian/indexers` and `~/.cache/librarian/deps` by the lock file, the Python pin and the Node pin. A project that verifies only in the queue fills the indexes on main with `checks outcome-plan COMMIT`. [Standards' workflow](../.github/workflows/standards.yml) restores and saves both.
- `checks fix [PART...]` applies the pinned formatters and safe lint fixes and names every changed file.
- `checks generate architecture` refreshes marked architecture sections from the import graph. The Python project declares an import-linter `root_package` in a flat or `src` layout.
- `checks explore [--seconds N] PART TEST...` draws fresh property examples for the selected tests. Set `--seconds` only when you want to stop exploration early. Use pytest node IDs, Cargo test filters or Vitest file filters. Commit a shrunk failure as an explicit example so the next run replays it.

## Inputs

A `[[check]]` table adds a command. Its `paths` are relative to the part and its `reads` are relative to the repository root. Give literal tracked paths. Omitting both makes the command depend on the entire part. A root `specs = "docs"` names the folder where the Markdown check accepts project documentation.

For a runner with many individual cases, [declare a case manifest](command-cases.md) to reuse each case independently.

The Python `rules` check rejects external process calls in tests. Under `symbol-rules`, `test-shell-boundary` allows each test file to reach one shell module. It uses the project's import-linter layers and follows test helpers and statically selected pytest fixtures, including autouse and `usefixtures`. Dynamic fixture lookup and plugin discovery are outside the check. A tracked `[[e2e]]` table in the root `checks.toml` allows the named file to cross module boundaries and start the program up to eight times.

Run `python -m standards_python boundaries PART` to see the routes to extra modules. It exits with status 1 on findings. Fake the collaborator or record its output and tool version. In this repository, refresh the Git snapshot fixtures in `checks/tests/data/` from `checks/` with `uv run --frozen --all-packages python -m tools.record_snapshots`.

A library lists the modules it offers to other repositories as `interfaces` under `[tool.standards]` in its `pyproject.toml`. By itself, that list makes `unused` count every public name in those modules as used. To have the names checked, run `python -m standards_python used-by CHECKOUT...` in the library's folder with a clean checkout of each repository that uses it, and commit the file it writes, named used-by.toml. `unused` then counts a public name as used only when another repository's code outside tests uses it. Run the command again when those repositories change. Record code that waits for its first user in `exceptions.toml`, with the reason. With `role = "runtime"`, `unused` lists the unclaimed names in its log and doesn't fail on them.

Python runs tests in a tracked copy with a fresh home. To run a tool from a test fixture, list its pin under `[tool.standards]` in the part's `pyproject.toml`. For example, `test_tools = ["UV", "NODE"]` makes uv, uvx, Node, npm and npx available. `RUST` selects the pinned rustup toolchain and `SCC` selects scc. The test and mutation keys include each selected version.

Add these optional inputs to the part that runs the tests. Run and verify both need the declared inputs when they select the test check.

| Part setting | Input to the test key |
| --- | --- |
| `test-env = ["WITNESS_MODE"]` | Value of the variable |
| `test-files = ["ROM_FILE"]` | Bytes in the named file |
| `test-trees = ["WITNESS_DIR"]` | Names and contents of regular files and directories, including empty directories |

File and directory variables may use absolute paths or paths relative to the part. Two mounts with identical contents can share evidence. Include a variable in `test-env` too if its path spelling affects the test. Keep fixtures stable during a run.

## Tools and measurements

Standards declares Python compatibility in `requires-python`, its interpreter in `.python-version` and its uv version in `tool.uv.required-version`. Python tool versions come from its lockfile. TypeScript installs its npm tools from the shipped lockfile beside the [tools manifest](../packages/typescript/src/standards_typescript/config/tools/package.json), which specifies the Node version. A missing or mismatched standalone tool reports the install command declared under `[tools]` in Standards' `checks.toml`.

Elapsed time never changes a check's verdict, splits a batch, triggers a retry or invalidates a Librarian pass. A tool must still finish its work and report a result. The same rules apply locally and in the merge queue.

`checks mutate [PART...]` measures surviving mutations. Python can reuse a kill if the mutation and killing test still match. Reusing a survivor also requires all tests that could kill it to match.

Executed checks write run and check spans under `~/.local/share/telemetry/standards`. The checks.elapsed gauge records command duration. The checks.phase gauge records the seconds spent on index warm-up, the checks stage, the publication plan and publishing. Each run span records the seconds its part and stage spent preparing, planning, running checks, refreshing the index, rechecking and settling outcomes, with the units it ran and reused. When a tool reports individual timings, the check span records them by scope. The `mutation.survivors` gauge includes zero counts. Import these measurements with `tuner collect`. Verification uses Librarian outcomes independently of telemetry.

To refresh the Python package's recorded tool output in the Standards checkout, run `uv run --frozen -q python -m tests.record` from `packages/python`.

## Build a Python CLI

`std.program` reads a command line into a record and ends the program with the right exit code. Declare the arguments on a frozen record and pipe `ARGV` through `parsed`.

```python
from pathlib import Path
from typing import final

from std.files import STDOUT
from std.program import ARGV, Option, Positional, about, parsed, program
from std.record import record
from std.schema import Whole
from std.stream import step


@final
class Depth(Whole, least=0): ...


@about("list a project folder")
@record
class Show:
    folder: Positional[Path] = Positional(text="project folder")
    max_depth: Option[Depth | None] = Option(default=None, short="-d")


@step
def listed(given: Show) -> str:
    return f"{given.folder} to depth {given.max_depth}\n"


if __name__ == "__main__":
    raise SystemExit(ARGV >> parsed(Show) >> listed >> STDOUT > program)
```

`catalog src -d 2` gives `listed` a `Show` with a path and a depth. The long option is `--max-depth`. Pass `parsed` a union of records for several commands. Each command takes its name from its class, so `OutcomePlan` becomes `outcome-plan`.

Use strings, integers, paths, enums, string literals or your own value types as values. Give a field a default to allow omission. A `FrozenList` takes repeated options or several values in the last positional slot. Use `Flag` for a switch and `OneOf` for groups of options that exclude each other. See [the Checks commands](../checks/src/checks/runtime/options.py) for examples. Invalid declarations raise `TypeError`. Invalid arguments print the reason and the usage and exit with status 2.

To test a command line without starting a program, pipe `Argv("catalog", "src", "-d", "2")` from `std.command` into `parsed(Show)`. It returns a `Result` with the record or the refusal.

## Write a lane brief

Run `checks brief PROJECT ISSUE ROLE FILE` with Home on your path. Use `worker` for an implementation lane or `integrator` to combine changes. Give the issue one nonempty **Deletion target** section and one nonempty **Acceptance** section. The command refuses a missing or ambiguous section before writing anything.

The brief preserves the issue sections in order and identifies the issue revision and template version. It tells the lane to check affected units and callers, preserve Librarian evidence and stop after pushing. The command writes the Markdown file and records the same brief on the issue as a named Home canvas, `brief-worker` or `brief-integrator`.

If recording fails, retry the same command. An identical regular file is safe to reuse. A changed revision or different contents require a fresh destination. Each role has one canvas per issue. Recording a later brief for that role replaces the earlier canvas. The command leaves issue claims and worktree creation to the project.
