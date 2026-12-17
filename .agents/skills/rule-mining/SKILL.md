---
name: rule-mining
description: Inspect an adopter codebase to discover possible new shared standards rules in any language. Use when someone asks what rules could be built next, with or without a suspected pattern.
---

# Mine a codebase for standards rules

Start with the repository. Pick the areas to inspect from its entry points, tests, and boundaries. Trace a few real operations from input through representation to use. Look for decisions callers must repeat, tests that reject constructible states, and nearby code that already expresses the same invariant more directly.

When the adopter handwrites a routine operation, first look for the standard library API or widely adopted dependency that already owns it. Check its behavior against the actual input, compatibility requirements and reading pattern. For Rust records, declare types for the data and consider Serde with a codec for the wire format. A completed document may decode into a vector, while a growing stream may need one record at a time. If the library supplies the caller’s guarantee, propose adopting it in the project. Pursue a shared check only for a recurring obligation the application still owns.

For a promising observation, search elsewhere in the adopter for both the pattern and legitimate lookalikes. Read the surrounding code. Check the shared standards and their fixtures for existing coverage. Judge whether the problem recurs or generalizes, whether the proposed change improves behavior or modeling, and what evidence a checker can see. A local fix or an existing rule may be the best conclusion. Avoid filling a quota.

Before promoting a finding, state the obligation in terms of what a caller can rely on. Remove the motivating API, syntax, and project-specific nouns. Apply it to a materially different operation and show what decision it predicts there. Two implementations of the same workaround count as one case. A slogan like “handle failures” needs a concrete test: which value or state would falsely claim success? Give a nearby case where the obligation permits a different choice. Label hypothetical transfer examples. Keep a finding local when the broader obligation adds no predictive power.

Present each surviving candidate individually. Link the source, give each suggestion its own labeled **Before** and **After** code blocks in the adopter’s language, and walk one concrete value or operation through both. State the principle that explains the improvement, the nearest case that should pass, and the limits of mechanical detection. Identify illustrative code and distinguish observed occurrences from inferred coverage. When a replacement changes how failure travels, show the code that delivers the promised outcome to the caller. Check the actual wrapper or runtime semantics.

If detection requires facts the checker cannot establish, identify what evidence would make the rule enforceable. Present the observation as a design finding until that evidence exists.

Deliver proposals for selection. An accepted candidate, its examples, and its scope of detection are the inputs to [rule authoring](../rule-authoring/SKILL.md).
