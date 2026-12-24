# Agents

## Holds

Lanes coordinate through librarian's holds. `.mcp.json` gives each session the librarian MCP tools, and the PreToolUse hook in `.claude/settings.json` refuses an edit that clashes with another agent's hold and names the holder.

- Before editing, claim the functions, classes and methods you will write with `mcp__librarian__claim`. When a claim or an edit clashes, ask the holder named in the refusal, or work elsewhere until the hold is released.
- On a long lane, `mcp__librarian__renew` keeps your holds alive.
- Once you push the branch, release your holds with `mcp__librarian__release`.

## Merge queue

Workers run focused tests for their changes and affected callers. The build leader verifies the integrated commit once in the checkout used for review. Start with `checks verify`. If evidence is missing, run `checks run` in that checkout and verify again. Join any run already covering those inputs. Let Librarian determine which outcomes and receipts still apply.

Keep the verdict and timing of every completed check. Investigate failures, timeouts and incomplete evidence before retrying.

Under [#974](https://github.com/orchestra-dev/standards/issues/974), the GitHub merge group uses `checks verify --reuse-proof` with read-only repository access. It rechecks eligibility and executes every unit missing evidence. After landing, trusted retention checks the successful run, attempt, Git tree, artifact digest and plan. It publishes eligible passes and passes the receipt for fresh executions directly to verification of that main push.
