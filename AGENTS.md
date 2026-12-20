# Agents

## Holds

Lanes coordinate through librarian's holds. `.mcp.json` gives each session the librarian MCP tools, and the PreToolUse hook in `.claude/settings.json` refuses an edit that clashes with another agent's hold and names the holder.

- Before editing, claim the functions, classes and methods you will write with `mcp__librarian__claim`. When a claim or an edit clashes, ask the holder named in the refusal, or work elsewhere until the hold is released.
- On a long lane, `mcp__librarian__renew` keeps your holds alive.
- Once you push the branch, release your holds with `mcp__librarian__release`.

## Merge queue

For this repository, the decision in [#974](https://github.com/orchestra-dev/standards/issues/974) applies to the merge queue. In a GitHub merge group, `checks verify --reuse-proof` accepts a complete proof for the exact tree. On a miss it runs only units missing evidence for their current keys. The queue has read-only repository access. It uploads a receipt of new passes for the merge commit. After landing, trusted retention checks the successful run, Git tree, artifact digest and keys against the merged checkout before publishing to main. Ordinary `checks verify` remains read-only.
