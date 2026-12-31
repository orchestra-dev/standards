# Outcome retention

Pin Standards with outcome snapshot support and adapt the verification, retention, and close signal workflows to your project. Run each command from the project's checkout using the pinned Standards `checks` project. Give only the retention job write access. The merge queue resolver uses the merge parents GitHub generates with the `MERGE` queue method. Set the queue checkout depth to at least the number of queued entries plus one for the base. [Verification workflow](../.github/workflows/standards.yml) · [Retention workflow](../.github/workflows/outcome-retention.yml) · [Close signal](../.github/workflows/outcome-close.yml)

## Start a new project

Use the same Standards, Librarian and std revisions for the runner and publisher. On a clean checkout of the current main tip, set `LIBRARIAN_OUTCOME_SCOPE=main` and run `checks run`, then `checks verify`. A PR or merge scope needs the published main snapshot. Set `LIBRARIAN_OUTCOME_RETENTION=enabled` on the repository when the verification and retention workflows are in place. Existing projects can keep earlier refs. Retired formats cannot prove a pass.

## Verify a queued change once

Check the merge group command. With `checks verify --reuse-proof`, test the change and affected callers locally and let the queue run every unit that lacks eligible evidence. Use Librarian's `impact` to find related tests. Include changes to fixtures and configuration when choosing tests. A local receipt cannot satisfy the merge group. Running the full project before committing would repeat the fresh executions in the queue.

After submission, start the next independent task in the same turn. Use a separate branch to keep the queued revision unchanged. If registering a watch ends the turn, defer it until all remaining work depends on the result. Then arrange notification, report the dependency and resume on notification. Never poll. On failure, read the failing step and reproduce it locally before submitting a fix.

A queue that runs only `checks verify` needs evidence in advance. Follow that project's publication requirements. For standalone verification, try `checks verify` when evidence may already exist. If evidence is missing, run `checks run` once and confirm with `checks verify` in the same checkout.

## Reuse a pass

On an origin with bounded outcomes, `checks run` and `checks verify` select the current main revision or the exact head of a unique open GitHub pull request targeting main. When the scope cannot be confirmed, `checks verify` reads the main snapshot and `checks run` keeps observations local. Set `LIBRARIAN_OUTCOME_SCOPE=main` or `LIBRARIAN_OUTCOME_SCOPE=pr/<number>` to select a scope explicitly. `checks run` stages observations for the starting commit and publishes those whose keys match the complete plan for that clean checkout. A run can publish observations even when you select only some parts or a check fails. Observations from a dirty checkout or an unavailable origin stay local. With outcome retention enabled, the merge queue requires the queue membership to resolve and reads main and the queued pull requests. A permissionless close workflow signals the trusted retention workflow. The latter checks live PR state for existing snapshot refs and runs current main or its verified ancestors. Main pushes and an hourly sweep also reconcile closures when the signal is absent or delayed, including for forks. An in-repository Standards checkout uses the merge revision's tools. When updating an external Standards pin, reconcile pending merges using their original pin before switching the workflow.

The plan contains only keys Librarian allows the runner to reuse. On standard error, `checks outcome-plan` reports for each part how many units can share a pass and counts the rest by the reason they need fresh execution, such as a check with no execution profile. Standard output stays the plan. A static fingerprint can help explain what changed. It cannot authorize publication. A pytest pass also needs an audit of every case for that function. A rejected read invalidates the pass across checkouts after sync. A mutation kill needs one audited witness. A survivor needs every candidate and the same membership and execution settings.

A successful full `checks run` writes a separate receipt for checks that require fresh execution. Librarian gives each run a new ID. The receipt binds it to the commit, index, working tree and all selected checks, including checks with reusable outcomes. Run `checks verify` in the same checkout before editing or committing. Verification checks the receipt against the current plan. Each new run executes these checks again.

For plans with only reusable outcomes, `checks verify --publish-proof` with `LIBRARIAN_OUTCOME_SCOPE=pr/<number>` can publish a complete proof. It requires a clean checkout and verifies the current origin evidence in read-only merge scope. Local execution receipts stay private. The queue rechecks eligibility, rejected reads and the exception counts against its base.

When a proof is incomplete, the queue runs missing static checks across all parts first. If any part fails, the queue stops before tests, doctests and command checks. A successful run combines both stages into one receipt. Each check belongs to one stage.

## From the queue to main

After the checks and exception counts pass, the queue uploads one JSON artifact named for the Git tree and workflow attempt. It lists each eligible key confirmed in private notes and whether a pytest read audit supports that pass. It also carries the receipt for fresh executions. The receipt identifies the GitHub run, attempt, commit and tree. A failed run produces no artifact. GitHub keeps the artifact for seven days.

A push to `main` calls trusted retention before verification. Only this job can write repository contents. It checks out the pushed commit and computes the verification keys and expected executions with `checks outcome-plan COMMIT --verification-keys FILE`. The importer requires one successful merge-group run for this repository, commit and tree on the main queue. It checks the attempt, artifact name, size and SHA-256 digest from GitHub. It rejects duplicate or out-of-plan keys, missing or unexpected audit evidence, changes to the selected checks and any mismatch with the landed tree.

Retention publishes only eligible outcomes while the planned revision remains the tip of main. It passes the checked receipt directly to the verification job for that push. The receipt never enters Librarian's reusable evidence. A missing or invalid artifact fails the import. Close signals, scheduled sweeps and manual runs never import queue artifacts.

In a disposable Standards fixture on a shared VM, the bounded snapshot retained 87,703 outcomes and reduced the largest tree from 43.8 MB to 26.8 KB. Cold local Git fetch took 0.35 s with the bounded snapshot and 3.83 s with the legacy ref. Importing and publishing through the migration CLI took 9.08 s. Publishing the legacy ref took 4.70 s. Fresh verification agreed on recorded, unproven and skipped results. Full warm verification took 80.90 s with bounded outcomes and 78.12 s with legacy outcomes in the single paired measurement. [Librarian issue #284](https://github.com/orchestra-dev/librarian/issues/284)
