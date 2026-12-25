# Outcome retention

Pin Standards with outcome snapshot support and adapt the verification, retention, and close signal workflows to your project. Run each command from the project's checkout using the pinned Standards `checks` project. Give only the retention job write access. The merge queue resolver uses the merge parents GitHub generates with the `MERGE` queue method. Set the queue checkout depth to at least the number of queued entries plus one for the base. [Verification workflow](../.github/workflows/standards.yml) · [Retention workflow](../.github/workflows/outcome-retention.yml) · [Close signal](../.github/workflows/outcome-close.yml)

## Start a new project

Use the same Standards, Librarian and std revisions for the runner and publisher. On a clean checkout of the current main tip, set `LIBRARIAN_OUTCOME_SCOPE=main` and run `checks run`, then `checks verify`. A PR or merge scope needs the published main snapshot. Set `LIBRARIAN_OUTCOME_RETENTION=enabled` on the repository when the verification and retention workflows are in place. Existing projects can keep earlier refs. Retired formats cannot prove a pass.

## Reuse a pass

On an origin with bounded outcomes, `checks run` and `checks verify` select the current main revision or the exact head of a unique open GitHub pull request targeting main. When the scope cannot be confirmed, `checks verify` reads the main snapshot and `checks run` keeps observations local. Set `LIBRARIAN_OUTCOME_SCOPE=main` or `LIBRARIAN_OUTCOME_SCOPE=pr/<number>` to select a scope explicitly. `checks run` stages observations for the starting commit and publishes those whose keys match the complete plan for that clean checkout. A run can publish observations even when you select only some parts or a check fails. Observations from a dirty checkout or an unavailable origin stay local. With outcome retention enabled, the merge queue requires the queue membership to resolve and reads main and the queued pull requests. A permissionless close workflow signals the trusted retention workflow. The latter checks live PR state for existing snapshot refs and runs current main or its verified ancestors. Main pushes and an hourly sweep also reconcile closures when the signal is absent or delayed, including for forks. An in-repository Standards checkout uses the merge revision's tools. When updating an external Standards pin, reconcile pending merges using their original pin before switching the workflow.

The plan contains only keys Librarian allows the runner to reuse. A static fingerprint can help explain what changed. It cannot authorize publication. A pytest pass also needs an audit of every case for that function. A rejected read invalidates the pass across checkouts after sync. A mutation kill needs one audited witness. A survivor needs every candidate and the same membership and execution settings.

A successful full `checks run` writes a receipt for checks that require fresh execution. Librarian gives each run a new ID and binds it to the commit, index, working tree and all selected checks. Run `checks verify` in the same checkout before editing or committing. Verification compares the receipt with the current plan.

### Local rule processes

On Linux, Standards can run the built-in Python, Rust and TypeScript ast-grep
scans under bubblewrap. Standards asks the glibc loader to identify shared
libraries in a separate workspace without project files. Librarian copies
the binary, loader, libraries, rules, utilities, configuration and selected
sources into a private workspace. Scans in a group share identical inputs
while each scan sees only its own selection. The version probe and scan see
the same read-only inputs and fixed environment. Each gets private scratch
space and neither can reach the host network.

For each scan, Librarian records the command, environment and visible paths
by digest, including file contents and executable modes. Standards checks
which rules and sources the scanner visited. A changed private copy or
missing coverage fails the check. When all the scans for one local execution
have evidence, the receipt covers them in order, including any extra scans
for named exceptions. Standards reconstructs the inputs before publication
and on `checks verify`. Librarian includes the evidence in the execution
stamp for that check. If a library changes or a utility appears, verification
reports the affected check as `unproven` even when the checkout and tool
version stay the same.

If preparation fails, Standards runs the scan once on the host. Project rules
and rewrites use the checkout. A group that includes a host scan has no
process proof. The rules log lists the inputs that still require execution.
These scans run on every invocation. The proof covers the syntax scan only.
Rust compiler analysis, build scripts, generated files and tests still need
their own input controls.

To check a new language adapter, compare the fresh and isolated commands on
the same files. Match their exit status, diagnostics and coverage. Then keep
the source fixed and change only the search results. Add a Python module or
TypeScript declaration earlier in the search order, or add `data.rs` beside
`data/mod.rs` in Rust. Both commands must see the change and the old proof
must fail. Remove the added file and check that both commands and the proof
return to their original values.

### Local Python scans

In a local Git checkout, `bool-rules` and `symbol-rules` can reuse a file that parsed completely and had no findings before exceptions. Librarian checks the file, its role, policy, tools and import lookups, including missing providers and stub precedence. A changed or uncertain input sends the file back to the scanner. Standards checks exceptions and test boundaries across the part on every run. Each check log reports how many files it scanned and reused.

The evidence stays in that worktree. If it changes or disappears, `checks verify` rejects a receipt that depended on it. Run `checks run` again to rebuild the evidence. CI and the merge queue scan these files independently.

### Publishing a pass

For plans with only reusable outcomes, `checks verify --publish-proof` with `LIBRARIAN_OUTCOME_SCOPE=pr/<number>` can publish a complete proof. It requires a clean checkout and verifies the current origin evidence in read-only merge scope. Local execution receipts stay private. The queue rechecks eligibility, rejected reads and the exception counts against its base. On a proof miss it runs every unit that lacks an eligible outcome.

## From the queue to main

After the checks and exception counts pass, the queue uploads one JSON artifact named for the Git tree and workflow attempt. It lists each eligible key confirmed in private notes and whether a pytest read audit supports that pass. It also carries the receipt for fresh executions. The receipt identifies the GitHub run, attempt, commit and tree. A failed run produces no artifact. GitHub keeps the artifact for seven days.

A push to `main` calls trusted retention before verification. Only this job can write repository contents. It checks out the pushed commit and computes the verification keys and expected executions with `checks outcome-plan COMMIT --verification-keys FILE`. The importer requires one successful merge-group run for this repository, commit and tree on the main queue. It checks the attempt, artifact name, size and SHA-256 digest from GitHub. It rejects duplicate or out-of-plan keys, missing or unexpected audit evidence, changes to the selected checks and any mismatch with the landed tree.

Retention publishes only eligible outcomes while the planned revision remains the tip of main. It passes the checked receipt directly to the verification job for that push. The receipt never enters Librarian's reusable evidence. A missing or invalid artifact fails the import. Close signals, scheduled sweeps and manual runs never import queue artifacts.

In a disposable Standards fixture on a shared VM, the bounded snapshot retained 87,703 outcomes and reduced the largest tree from 43.8 MB to 26.8 KB. Cold local Git fetch took 0.35 s with the bounded snapshot and 3.83 s with the legacy ref. Importing and publishing through the migration CLI took 9.08 s. Publishing the legacy ref took 4.70 s. Fresh verification agreed on recorded, unproven and skipped results. Full warm verification took 80.90 s with bounded outcomes and 78.12 s with legacy outcomes in the single paired measurement. [Librarian issue #284](https://github.com/orchestra-dev/librarian/issues/284)
