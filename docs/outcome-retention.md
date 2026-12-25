# Outcome retention

Pin Standards with outcome snapshot support and adapt the verification, retention, and close signal workflows to your project. Run each command from the project's checkout using the pinned Standards `checks` project. Give only the retention job write access. The merge queue resolver uses the merge parents GitHub generates with the `MERGE` queue method. Set the queue checkout depth to at least the number of queued entries plus one for the base. [Verification workflow](../.github/workflows/standards.yml) · [Retention workflow](../.github/workflows/outcome-retention.yml) · [Close signal](../.github/workflows/outcome-close.yml)

## Start a new project

Use the same Standards, Librarian and std revisions for the runner and publisher. On a clean checkout of the current main tip, set `LIBRARIAN_OUTCOME_SCOPE=main` and run `checks run`, then `checks verify`. A PR or merge scope needs the published main snapshot. Set `LIBRARIAN_OUTCOME_RETENTION=enabled` on the repository when the verification and retention workflows are in place. Existing projects can keep earlier refs. Retired formats cannot prove a pass.

## Reuse a pass

On an origin with bounded outcomes, `checks run` and `checks verify` select the current main revision or the exact head of a unique open GitHub pull request targeting main. When the scope cannot be confirmed, `checks verify` reads the main snapshot and `checks run` keeps observations local. Set `LIBRARIAN_OUTCOME_SCOPE=main` or `LIBRARIAN_OUTCOME_SCOPE=pr/<number>` to select a scope explicitly. `checks run` stages observations for the starting commit and publishes those whose keys match the complete plan for that clean checkout. A run can publish observations even when you select only some parts or a check fails. Observations from a dirty checkout or an unavailable origin stay local. With outcome retention enabled, the merge queue requires the queue membership to resolve and reads main and the queued pull requests. A permissionless close workflow signals the trusted retention workflow. The latter checks live PR state for existing snapshot refs and runs current main or its verified ancestors. Main pushes and an hourly sweep also reconcile closures when the signal is absent or delayed, including for forks. An in-repository Standards checkout uses the merge revision's tools. When updating an external Standards pin, reconcile pending merges using their original pin before switching the workflow.

The plan contains only keys Librarian allows the runner to reuse. A static fingerprint can help explain what changed. It cannot authorize publication. A pytest pass also needs an audit of every case for that function. A rejected read invalidates the pass across checkouts after sync. A mutation kill needs one audited witness. A survivor needs every candidate and the same membership and execution settings.

A successful full `checks run` writes a receipt for checks that require fresh execution. Librarian gives each run a new ID and binds it to the commit, index, working tree and all selected checks. Run `checks verify` in the same checkout before editing or committing. Verification compares the receipt with the current plan.

### Changes to Standards

When Standards runs from a separate checkout or an installed package, local
receipts track what each built-in check reads. An edit to a Python rule
affects the Python scan, exception validation and any generated guidance
that includes Python. A scanner utility affects the scan alone. An example
affects guidance alone. A new commit that changes only the Standards docs
leaves the receipt valid.

Each language adapter declares its package directory and rule catalogs.
Standards selects the catalogs each check uses. Librarian records relative
paths, file contents, executable modes and directory membership. Changes to
unclassified files affect the whole adapter. Changes to the shared runner
or its pins affect every adapter. Workers share the initial snapshot.
Standards checks it again before accepting the command.

If an execution stamp changes, `checks verify` reports the affected checks
as unproven and rejects the receipt. A matching stamp confirms the previous
execution. Skipping work on the next `checks run` requires a separate proof.
CI and shared results retain their existing revision checks.

### Local syntax scans

Standards runs its built-in Python, Rust, TypeScript and TSX syntax rules in
a fresh WebAssembly instance per file on eligible local runs. Each instance
uses the same pinned ast-grep libraries as the command line scanner. It
receives the effective rules and utilities, the source path and the source
text. It has private memory, a fixed hash seed and one response channel.
Requests for a clock, files, environment variables, network access, processes
or additional randomness trap. A trap or an invalid response fails the scan.

Librarian records the exact file argument and the ordered set of rule IDs
and contents. The pinned scanner matches each rule independently against
the same syntax tree. When a rule changes, Standards sends only new and
changed rules for files that previously parsed completely and had no raw
findings in this Git worktree. Removing a rule changes the receipt without
requiring another scan of the remaining clean rules. A changed file, a
parser recovery or any raw finding requires all rules for that file.
Standards applies exceptions after collecting the results.

The runtime, host code, module, configuration, grammar, utilities and pass
selection are shared inputs. Changing one requires the entire pass to run.
Rules outside the pass stay in the request for registry validation.
Standards checks that the scanner reports every requested rule for each
file before combining new results with earlier clean results.

Python also checks the source with its own parser. It recognizes the
pinned grammar's recovery on
valid Python 3.15 lazy imports only when every error is an import modifier
and Python accepts the whole file. Python proofs include the interpreter,
parser files, integer conversion and recursion limits, and warning policy.
If a thread can override that policy without exposing its current filters,
Standards scans Python files fresh.

Standards reconstructs the ordered calls before publishing a local receipt
and on `checks verify`, including separate passes for named exceptions.
A missing or corrupt proof cannot confirm the receipt. The rules log
lists the files scanned and reused and counts rule and file pairs sent
to the scanner or retained from the previous pass. CI, merge groups and
other checkouts cannot consume these local results.

When a group contains project rules, unknown inputs or an unsupported
configuration, Standards runs fresh scans. On Linux it can isolate the
native scanner under bubblewrap. Librarian tracks the binary, loader, shared
libraries, command, environment and visible files. The version probe and scan
see the same read-only inputs. A changed private copy or missing coverage
fails the check. If preparation fails, Standards uses the host and records
no process proof. These native scans always run.

### Adding a language

Identify the smallest check whose result depends entirely on its request.
Keep the implementation in Standards and give Librarian the complete call
identity and outcome. Keep configuration, path selection and any global
judgment such as exceptions outside the per-file reuse decision. For a
check that combines rules, split them only if each rule gives the same
result alone as in the group. Otherwise keep the group as one operation.
For a check that follows imports, include each search result and every earlier
candidate that was absent. Generated files, build scripts and tests need
their own evidence.

Compare fresh, isolated and reused findings on identical edits, including
locations, rule IDs, named exceptions and per-file coverage. Change one
input at a time. Add an earlier module provider, change a utility, change
a runtime or remove a proof. Confirm the affected calls run again and
`checks verify` rejects the old receipt. Finally time the full local
`checks run` after an edit and report initial execution separately.

### Local Python scans

In a local Git checkout, `bool-rules` and `symbol-rules` can reuse a file that parsed completely and had no findings before exceptions. Librarian checks the file, its role, policy, tools and import lookups, including missing providers and stub precedence. A changed or uncertain input sends the file back to the scanner. Standards checks exceptions and test boundaries across the part on every run. Each check log reports how many files it scanned and reused.

For example, renaming a local variable inside a top-level Python function
can leave an importer's result valid. Librarian reparses the changed
provider and compares the declarations, signatures, source positions,
class bodies and import search order that the importer could see. Reading
the module directly or inspecting a function's definition requires the
complete file. Stubs and package parents also keep their full content
checks. Before accepting a result, Librarian rechecks the exact files it
used, including the new bytes of a provider whose declarations matched.

Adding a file to the scan also matters when a rule checks whether its
provider belongs to the selected files. Librarian records that answer for
each import. Standards still checks test boundaries across the whole part.

Some Python rules depend on which APIs a project provides. Standards
queries those APIs once. Librarian records the answer and the complete
import searches behind it. If a provider changes, Standards repeats the
query. An unchanged answer preserves clean results for files whose other
inputs still match. An incomplete query requires a fresh scan.

The evidence stays in that worktree. If it changes or disappears, `checks verify` rejects a receipt that depended on it. Run `checks run` again to rebuild the evidence. CI and the merge queue scan these files independently.

### Publishing a pass

For plans with only reusable outcomes, `checks verify --publish-proof` with `LIBRARIAN_OUTCOME_SCOPE=pr/<number>` can publish a complete proof. It requires a clean checkout and verifies the current origin evidence in read-only merge scope. Local execution receipts stay private. The queue rechecks eligibility, rejected reads and the exception counts against its base. On a proof miss it runs every unit that lacks an eligible outcome.

## From the queue to main

After the checks and exception counts pass, the queue uploads one JSON artifact named for the Git tree and workflow attempt. It lists each eligible key confirmed in private notes and whether a pytest read audit supports that pass. It also carries the receipt for fresh executions. The receipt identifies the GitHub run, attempt, commit and tree. A failed run produces no artifact. GitHub keeps the artifact for seven days.

A push to `main` calls trusted retention before verification. Only this job can write repository contents. It checks out the pushed commit and computes the verification keys and expected executions with `checks outcome-plan COMMIT --verification-keys FILE`. The importer requires one successful merge-group run for this repository, commit and tree on the main queue. It checks the attempt, artifact name, size and SHA-256 digest from GitHub. It rejects duplicate or out-of-plan keys, missing or unexpected audit evidence, changes to the selected checks and any mismatch with the landed tree.

Retention publishes only eligible outcomes while the planned revision remains the tip of main. It passes the checked receipt directly to the verification job for that push. The receipt never enters Librarian's reusable evidence. A missing or invalid artifact fails the import. Close signals, scheduled sweeps and manual runs never import queue artifacts.

In a disposable Standards fixture on a shared VM, the bounded snapshot retained 87,703 outcomes and reduced the largest tree from 43.8 MB to 26.8 KB. Cold local Git fetch took 0.35 s with the bounded snapshot and 3.83 s with the legacy ref. Importing and publishing through the migration CLI took 9.08 s. Publishing the legacy ref took 4.70 s. Fresh verification agreed on recorded, unproven and skipped results. Full warm verification took 80.90 s with bounded outcomes and 78.12 s with legacy outcomes in the single paired measurement. [Librarian issue #284](https://github.com/orchestra-dev/librarian/issues/284)
