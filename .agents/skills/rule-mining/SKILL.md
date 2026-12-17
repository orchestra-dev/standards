---
name: rule-mining
description: Inspect an adopter codebase to discover possible new shared standards rules in any language. Use when someone asks what rules could be built next, with or without a suspected pattern.
---

# Mine a codebase for standards rules

Start with the repository. Pick the areas to inspect from its entry points, tests, and boundaries. Trace a few real operations from input through representation to use. Look for decisions callers must repeat, tests that reject constructible states, and nearby code that already expresses the same invariant more directly.

Name the code pattern the proposed rule would prohibit. Describe the evidence a checker can use to recognize it and distinguish a legitimate lookalike. Try that distinction on real code. If a library provides the desired behavior, use it in the replacement example. A library recommendation alone establishes no prohibited pattern. Drop that lead and inspect another operation.

For a promising observation, search elsewhere in the adopter for both the pattern and legitimate lookalikes. Read the surrounding code. Check the shared standards and their fixtures for existing coverage. Judge whether the problem recurs or generalizes, whether the proposed change improves behavior or modeling, and what evidence a checker can see. When an existing rule already covers the case, continue searching. Avoid filling a quota.

Before promoting a finding, state the obligation in terms of what a caller can rely on. Remove the motivating API, syntax, and project-specific nouns. Apply it to a materially different operation and show what decision it predicts there. Two implementations of the same workaround count as one case. A slogan like “handle failures” needs a concrete test: which value or state would falsely claim success? Give a nearby case where the obligation permits a different choice. Label hypothetical transfer examples. Keep a finding local when the broader obligation adds no predictive power.

Present each surviving candidate individually. Link the source, give each suggestion its own labeled **Before** and **After** code blocks in the adopter’s language, and walk one concrete value or operation through both. State the principle that explains the improvement, the nearest case that should pass, and the limits of mechanical detection. Identify illustrative code and distinguish observed occurrences from inferred coverage. When a replacement changes how failure travels, show the code that delivers the promised outcome to the caller. Check the actual wrapper or runtime semantics.

If the distinction depends on intent a checker cannot observe, narrow the restriction to a case it can recognize or discard it and continue searching. After inspecting several operations, report when none produced a new enforceable rule. Keep project cleanup and dependency migration out of the candidate list.

Deliver proposals for selection. An accepted candidate, its examples, and its scope of detection are the inputs to [rule authoring](../rule-authoring/SKILL.md).
