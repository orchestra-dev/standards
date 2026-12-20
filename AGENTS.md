# Agents

## Holds

Lanes coordinate through librarian's holds. `.mcp.json` gives each session the librarian MCP tools, and the PreToolUse hook in `.claude/settings.json` refuses an edit that clashes with another agent's hold and names the holder.

- Before editing, claim the functions, classes and methods you will write with `mcp__librarian__claim`. When a claim or an edit clashes, ask the holder named in the refusal, or work elsewhere until the hold is released.
- On a long lane, `mcp__librarian__renew` keeps your holds alive.
- Once you push the branch, release your holds with `mcp__librarian__release`.

## Merge queue

Run `checks run` and then `checks verify` before committing. Ordinary verification reads eligible outcomes and the receipt for fresh executions from the last full run on that exact checkout. Every new run executes units that require fresh evidence.

Under [#974](https://github.com/orchestra-dev/standards/issues/974), the GitHub merge group uses `checks verify --reuse-proof` with read-only repository access. It rechecks eligibility and executes every unit missing evidence. After landing, trusted retention checks the successful run, attempt, Git tree, artifact digest and plan. It publishes eligible passes and passes the receipt for fresh executions directly to verification of that main push.
