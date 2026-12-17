---
name: rule-authoring
description: Turn a selected standards rule candidate into a tested shared check in the appropriate language package.
---

# Author a standards rule

## Refine the selected rule

Start from the selected candidate and its adopter evidence. For open-ended discovery, use [rule mining](../rule-mining/SKILL.md). Read the code and its callers, link the source, and check existing rules and fixtures for overlap. State the general [principle](../../../PRINCIPLES.md) and the concrete problem it addresses. Explain any gap in existing coverage.

Start with the restricted pattern and a legitimate lookalike. Verify that the checker can distinguish them using evidence available in the code. For a restriction on handwritten library work, make the failing fixture exercise the prohibited implementation even when it produces correct output. Use the established library in the passing fixture and verify that the application’s own conversion or validation also passes. If the distinction requires guessing intent, narrow the candidate or return it to mining.

Show the smallest **before** and **after** code examples in the adopter’s language. Walk through the same value or operation in each. Explain what can go wrong before, how the replacement prevents it, and what callers still need to validate. Identify any change to behavior, public interfaces, or external formats. Label illustrative code.

Explain why the principle favors the after example over the before example. If both satisfy it, identify the actual invariant before proposing a checker.

Describe the evidence a checker could recognize. Give a similar legitimate example that should pass, and explain the difference. When the evidence only supports a narrower check, state its limits.

Before fixing matcher scope, scan the adopter and inspect contrasting hits. For a proposed error path, follow the error to the caller and check whether state changes before rejection. Report pattern matches separately from demonstrated failures.

Carry forward the caller guarantee and the second, materially different case that established its scope. Document which manifestations the checker can prove. Use the motivating example as a regression fixture. Organize fixtures around the materially different uses of the restricted feature and the declarative form each should take. If the first matcher covers only one use, document the other uses and the evidence needed to cover them. A missing spelling of an existing rule belongs in that rule’s fixtures.

## Implement and verify

Follow the relevant language package’s existing checker and fixture conventions. The diagnostic should identify the decision the author can change and suggest the simplest representation or operation that preserves the intended behavior.

Test the original pattern, the replacement, and the legitimate lookalike. Choose additional cases for the distinctions the checker relies on, such as type identity, scope, or input boundaries. Run the relevant rule tests and scan the motivating adopter. Inspect actual findings. If the replacement’s behavior is uncertain, compile or exercise it separately.

Report what was tested and where the rule applies. For a request to land the change, follow the current [repository checks](../../../README.md) and [merge verification procedure](../../../docs/outcome-retention.md), then confirm the change on main.
