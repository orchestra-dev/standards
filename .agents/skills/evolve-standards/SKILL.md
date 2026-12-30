---
name: evolve-standards
description: Survey a codebase against its engineering standards, show concrete before and after code in chat, and ask which rules to add, change, keep or retire. Implement approved changes in the standards and then in the consuming project when requested. Works across languages and mixed repositories.
---

# Evolve engineering standards

Use this process for a standards walkthrough or a migration based on its decisions.
For language-specific evidence use the matching companion in the sibling directory
`evolve-standards-rust`, `evolve-standards-python` or `evolve-standards-typescript`.
Read its language section once. For other languages use the local type checker,
test runner, linters and repository conventions.

## Identify the contract

- Identify each checkout, revision, active profile, pinned rules version and
  generated guidance. Find the source of each rule. Check for newer upstream
  decisions and distinguish them from what the consumer actually runs.
- Recover prior decisions, open questions and permission to edit from the conversation.
  Start at the requested stage. An approved implementation request can already
  supply the decisions. A survey alone stays read-only.
- Inventory production code, input adapters, tests and authored data separately.
  Use available compiler reports or structured queries, then follow real examples
  from caller to owner to a test. Record what was searched and what was sampled.
  Distinguish an existing violation, an enforcement gap and a proposed change
  in policy. Look for costs caused by an overly broad rule as well.

## Discuss concrete choices

1. Present small numbered batches directly in chat. Give a source link and a
   short faithful **Before** snippet, then a plausible **After** in the same
   language. Label abridgments. Show the caller when its responsibilities change.
2. Explain the invariant or failure in ordinary language, the cost of the
   proposed rule and a legitimate counterexample. Include patterns to keep.
   Prefer examples that let a type or construction step remove a later decision.
3. Recommend a precise rule and offer meaningful alternatives. Ask the user
   to choose by number, using the available question UI or chat. Preserve
   free-form qualifications, especially when they generalize beyond the example.
   Track each decision as accepted, rejected or open. Never treat silence as assent.
4. When useful, exercise a suspected gap on a temporary copy. Run the intact
   case, an intentionally wrong result and a missing or empty input through the
   actual reader, then restore and rerun. Distinguish a passing malformed fixture
   from a surviving code mutant. Preserve the independence of recorded evidence.
5. Summarize the agreed rules and unresolved tradeoffs. If the request was only
   for discussion, stop here. When implementation is already authorized, proceed
   with the decided items.

## Apply and verify an approved migration

- Change the owning standards first. Pair a failing fixture with a legitimate
  near miss. Prefer compiler or schema evidence where syntax is ambiguous.
  Report review candidates separately from hard failures and state what escapes
  detection. Regenerate derived guidance using the project's generator.
- Move the consumer to the tested rules through its ordinary pin or integration
  path. Verify the revision actually executed. Do not pin an inaccessible local
  commit. If publication remains pending, test locally and identify the pending step.
- Follow each decision through construction, restore, use and callers.
  Migrate authored data and tests in lockstep. Preserve external formats where
  required, check both directions of a conversion and compare old and new cases
  by identity and meaning. Keep independently measured expectations separate.
- Check the affected inventory and negative cases. Use the shared verification
  procedure for the integrated revision. For each decision, report the affected
  code, proof, remaining exceptions and any failing step. Respect the scope of
  authorization for pushing, merging and cleanup. Once a requested landing is
  confirmed, remove only the landed worktrees and branches owned by the task
  and verify their removal.
