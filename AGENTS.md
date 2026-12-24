# Agents

## Holds

Lanes coordinate through librarian's holds. `.mcp.json` gives each session the librarian MCP tools, and the PreToolUse hook in `.claude/settings.json` refuses an edit that clashes with another agent's hold and names the holder.

- Before editing, claim the functions, classes and methods you will write with `mcp__librarian__claim`. When a claim or an edit clashes, ask the holder named in the refusal, or work elsewhere until the hold is released.
- On a long lane, `mcp__librarian__renew` keeps your holds alive.
- Once you push the branch, release your holds with `mcp__librarian__release`.

## Merge queue

Workers test affected code and callers. The build leader owns verification of the integrated commit in one checkout. Join any run covering the same inputs. Use `checks verify` when existing evidence may suffice. For missing proof, use `checks run` once and confirm success with `checks verify`. Let Librarian determine reuse. Keep each verdict and elapsed time. Investigate failures and interruptions.

Under [#974](https://github.com/orchestra-dev/standards/issues/974), the GitHub merge group uses `checks verify --reuse-proof` with read-only repository access. It rechecks eligibility and executes every unit missing evidence. After landing, trusted retention checks the successful run, attempt, Git tree, artifact digest and plan. It publishes eligible passes and passes the receipt for fresh executions directly to verification of that main push.
