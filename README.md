# Standards

Shared tool configuration and checks that hold Python, Rust and TypeScript projects to one design: a pure **core** of data and pure functions, and a thin **shell** that performs the effects and calls it. [PRINCIPLES.md](PRINCIPLES.md) says why; [GLOSSARY.md](GLOSSARY.md) defines the terms. A project pins a commit of this repository.

Install [uv](https://docs.astral.sh/uv/), declare the project's parts in its `checks.toml`, and run their checks from its root:

```bash
uv run --frozen -q --all-packages --project /path/to/standards/checks python -I -m checks run [PART...]
uv run --frozen -q --all-packages --project /path/to/standards/checks python -I -m checks verify
uv run --frozen -q --all-packages --project /path/to/standards/checks python -I -m checks mutate [PART...]
uv run --frozen -q --all-packages --project /path/to/standards/checks python -I -m checks fix [PART...]
```

- A `[[check]]` table in `checks.toml` adds a command for `checks run` to run. Its key reads the folders and files it names: `paths` from the part's folder, `reads` from the repository root, as plain paths like `checks` or `checks.toml`, never globs. A check that names none reads its whole part. A root `specs = "docs"` names the project's specs folder from the repository root, where the Markdown check accepts any Markdown file. A named folder or file Git doesn't track fails the run.
- A `[[part]]` can declare environment inputs for its built-in `test` check. Both `checks run` and `checks verify` require these inputs when they select `test`. `test-env = ["WITNESS_MODE"]` keys the test on the exported value. `test-files = ["ROM_FILE"]` keys the test on the bytes of the named file. `test-trees = ["WITNESS_DIR"]` keys the test on the names and contents within the named directory, including empty directories. Its entries must be regular files or directories.
- File and directory variables may use absolute paths or paths relative to the part. Delivery and verification can use different mounts with identical contents. Declare a name in `test-env` as well if the test depends on the spelling of the path. Keep fixtures stable while the test runs.
- A check can have several units. For example, the Python test check treats each test function as a unit. Librarian computes a key for each unit from the inputs it reads. When a key changes, `checks run` runs the unit again. It reuses passes for the other keys and pushes the new passes it records. In this repository, run `checks run` on the branch before `gh pr merge <n>`. The merge queue runs `checks verify` on the proposed merge. It looks up the pass for each unit's key on that tree and reports any missing passes. A missing pass blocks the merge.
- Run `checks mutate` in a development job or through cron to measure mutation survivors. It runs for every part by default, or for the parts you name. The Python runner can reuse a kill when the mutation and its killing test still match. Reusing a survivor also requires the full set of tests that could kill it to match. A timeout leaves the unfinished work eligible for retry. Completed functions write a `mutation.survivors` gauge, including zero, to `~/.local/share/telemetry/standards`. Run `tuner collect` to import the readings. Each reading identifies the repository, part, language and function.
- `checks fix` applies each part's formatters and safe lint fixes with their pinned tools and config and names each file it changes. Record the tool outputs a package's tests replay with by running `cd packages/python && uv run --frozen -q python -m tests.record`.
- Tests run each rule in process: they call the rule's function, or pass its failing and passing case through the case runner in `standards_testkit.cases`. A test that starts the whole program fails the `starts-own-program` rule, unless the root `checks.toml` declares its file in an `[[e2e]]` table. Such a file tests only the wiring, with at most 8 starts of the program, and imports its runner from `standards_testkit.end_to_end`.

## Outcome retention

Pin Standards with outcome snapshot support and adapt the [verification workflow](.github/workflows/standards.yml) and [retention workflow](.github/workflows/outcome-retention.yml) to your project. Run each command from the project's checkout using the pinned Standards `checks` project. Give only the retention job write access. The [merge queue resolver](.github/merge_group_outcomes.py) uses the merge parents GitHub generates with the `MERGE` queue method. Set the queue checkout depth to at least the number of queued entries plus one for the base.

1. With `LIBRARIAN_OUTCOME_RETENTION` unset, dispatch **Outcome retention** on `main` with `migrate` selected. The workflow builds the full plan for current main and imports matching observations into the bounded snapshot. The legacy ref remains available during cutover.
2. On a fresh checkout of the same `main` revision, run `checks verify` with the scope unset and again with `LIBRARIAN_OUTCOME_SCOPE=main`. Compare recorded, unproven, and skipped results. Set the repository variable `LIBRARIAN_OUTCOME_RETENTION=enabled` once the results agree. Rerun the import if main advanced between verification and cutover.
3. Switch local runs and any other consumers to scoped outcomes. When every consumer has switched, dispatch **Outcome retention** with both `migrate` and `retire_legacy` selected to remove the legacy outcome ref.

After cutover, use `LIBRARIAN_OUTCOME_SCOPE=pr/123` at the open pull request's head or `LIBRARIAN_OUTCOME_SCOPE=main` at current main. `checks run` stages observations for the starting commit and publishes those whose keys match the complete plan for that clean checkout. A run can publish observations even when you select only some parts or a check fails. Observations from a dirty checkout or an unavailable origin stay local. The merge queue reads main and the queued pull requests, with main-only verification when it cannot confirm the queue membership. If main advances during promotion, rerun the failed retention workflow to plan current main and the same merge commit again.

The plan covers every declared verification key and current aggregate mutation keys. Exact mutation kills and survivors depend on generated mutants and runtime test membership. Regenerate that evidence with `checks mutate` after migration if you use it.

Verification for a push to `main` also reads snapshots from pull requests merged in that push. This keeps their evidence available while the retention workflow promotes it.

In a disposable Standards fixture on a shared VM, the bounded snapshot retained 87,703 outcomes and reduced the largest tree from 43.8 MB to 26.8 KB. Cold local Git fetch took 0.35 s with the bounded snapshot and 3.83 s with the legacy ref. Importing and publishing through the migration CLI took 9.08 s. Publishing the legacy ref took 4.70 s. Fresh verification agreed on recorded, unproven and skipped results. Full warm verification took 80.90 s with bounded outcomes and 78.12 s with legacy outcomes in the single paired measurement. [Librarian issue #284](https://github.com/orchestra-dev/librarian/issues/284)
