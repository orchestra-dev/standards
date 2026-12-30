# Agents

## Holds

Lanes coordinate through librarian's holds. `.mcp.json` gives each session the librarian MCP tools, and the PreToolUse hook in `.claude/settings.json` refuses an edit that clashes with another agent's hold and names the holder.

- Before editing, claim the functions, classes and methods you will write with `mcp__librarian__claim`. When a claim or an edit clashes, ask the holder named in the refusal, or work elsewhere until the hold is released.
- On a long lane, `mcp__librarian__renew` keeps your holds alive.
- Once you push the branch, release your holds with `mcp__librarian__release`.

## Merge queue

For queued changes, use Librarian's `impact` to find affected callers and run focused tests locally. Leave the full run to the merge queue. For standalone verification, use `checks verify` if evidence may exist. If evidence is missing, run `checks run` once and then `checks verify` in the same checkout.

After submitting the PR, start independent work in the same turn. Keep the queued revision unchanged. Defer any watch that ends the turn until all remaining work depends on the result. Never poll or duplicate a run. Reproduce failures with focused tests before resubmitting. The [merge group](docs/outcome-retention.md) runs `checks verify --reuse-proof` and trusted retention supplies its receipt to main.
