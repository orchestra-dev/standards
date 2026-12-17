---
name: rule-mining
description: Inspect an adopter codebase to discover possible new shared standards rules in any language. Use when someone asks what rules could be built next, with or without a suspected pattern.
---

# Mine a codebase for standards rules

Start with a recurring design choice. Which language feature or family of patterns makes readers reconstruct information that the code could declare directly? Name the restriction and the preferred form an author could choose before writing a function. Inspect correct, tested code as well as failures. A change can earn its place by making relationships, states or operations legible.

Trace materially different uses in the adopter. Show what the reader has to infer in each and where the replacement states it. Check which variants belong together and find the closest use that should pass. When an established library owns the operation, use its ordinary representation and verify that it preserves the required behavior.

Compare the proposed restriction with the shared rules and fixtures. Another spelling of an existing violation is maintenance for that check. A single bug or an unusual combination of visibility, call shape and fallback may justify a local fix. Continue mining for a design choice that matters across operations. A single method or feature can qualify when restricting it changes how authors represent a whole class of problems.

Present each surviving candidate individually. Link the source, give each suggestion its own labeled **Before** and **After** code blocks in the adopter’s language, and walk one concrete value or operation through both. State the principle that explains the improvement, the nearest case that should pass, and the limits of mechanical detection. Identify illustrative code and distinguish observed occurrences from inferred coverage. When a replacement changes how failure travels, show the code that delivers the promised outcome to the caller. Check the actual wrapper or runtime semantics.

If the distinction depends on intent a checker cannot observe, identify which parts of the family can be checked reliably. If only an incidental expression remains, discard the lead and continue searching. After inspecting several operations, report when none produced a new enforceable rule. Keep project cleanup and dependency migration out of the candidate list.

Deliver proposals for selection. An accepted candidate, its examples, and its scope of detection are the inputs to [rule authoring](../rule-authoring/SKILL.md).
