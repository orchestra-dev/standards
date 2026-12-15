from functools import partial
from typing import Final

from checks.languages.shared import standard_run, standard_wanted
from checks.runtime import schemas
from standards_testkit.helpers import manifests, ok
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    ReadableMapping,
    ReadableSequence,
)
from std.decode import decoded_json
from std.result import Err, Result
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Finding, Outcome
lazy from checks.rules.repository.policy import Policy
lazy from std.schema import Malformed

from standards_typescript.languages import payloads, typescript
from standards_typescript.rules import (
    layering,
    staleness,
    tool_config,
    tool_output,
)
from standards_typescript.rules.knip import KnipSetup, run, wanted
from standards_typescript.rules.layering import Mapped
from standards_typescript.rules.staleness import Audit, LintAudit, LintRule
from standards_typescript.rules.tool_config import OxlintRead, StrykerConfig

DECODERS: Final = typescript.DECODERS


def refusal[T](found: Result[T, Malformed]) -> str:
    assert isinstance(found, Err)
    return found.error.message


def layer_maps(
    texts: ReadableMapping[str, str],
) -> OrderedMapping[str, Result[FrozenList[Mapped], Malformed]]:
    return FrozenOrderedDict(
        (path, decoded_json(text, FrozenList[Mapped]))
        for path, text in texts.items()
    )


def stryker_config_of(
    text: str | None,
    *,
    path: str = "stryker.config.json",
) -> Result[StrykerConfig, Malformed]:
    return tool_config.stryker_config_of(
        payloads.decode_stryker(text) if text is not None else None,
        path=path,
    )


def mutation_exclusions(
    texts: ReadableMapping[str, str],
) -> Result[FrozenList[str], Malformed]:
    return tool_config.mutation_exclusions(layer_maps(texts))


def oxlint_read(texts: ReadableMapping[str, str]) -> OxlintRead:
    declared = manifests(
        FrozenOrderedDict(
            (path, text)
            for path, text in texts.items()
            if path.endswith("package.json")
        ),
    )
    return OxlintRead(
        texts=FrozenOrderedDict(texts.items()),
        manifests=FrozenOrderedDict(declared.items()),
    )


def oxlint(text: str, status: int) -> Result[Outcome, Malformed]:
    return tool_output.oxlint(typescript.decoded_oxlint(text), status=status)


def knip(text: str, status: int = 0) -> Result[Outcome, Malformed]:
    return tool_output.knip(typescript.decoded_knip(text), status=status)


def vitest_report(
    text: str | None,
    root: str,
) -> Result[FrozenList[Finding], Malformed]:
    return typescript.vitest_findings(text, root=root)


def layers_of(
    files: ReadableSequence[str],
    texts: ReadableMapping[str, str],
    *,
    listing_kind: layering.LayerListing = layering.LayerListing.ALL,
) -> Result[Outcome, Malformed]:
    return layering.run(
        files, manifests=manifests(texts), listing_kind=listing_kind
    )


def knip_run(
    setup: KnipSetup,
    texts: ReadableMapping[str, str],
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    return run(
        setup,
        texts=texts,
        exceptions=exceptions,
        records=schemas.staged(DECODERS, want=partial(wanted, texts)),
    )


def audit(report: str, scope: str) -> Audit:
    return Audit(
        report=typescript.read_lint_report(report),
        scope=FrozenOrderedSet(typescript.listed_paths(scope)),
    )


def lint_audit(
    main: Audit,
    imports: Audit | None,
    rules: str | None,
) -> LintAudit:
    return LintAudit(
        main=main,
        imports=imports,
        untyped_rules=payloads.decode_lint_rules(rules) >> FrozenList[LintRule]
        if rules is not None
        else None,
    )


def stale_knip(
    reports: ReadableSequence[str],
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    return staleness.knip(
        FrozenList(map(typescript.decoded_knip, reports)),
        exceptions=exceptions,
    )


def policy_run(asked: Policy, texts: ReadableMapping[str, str]) -> Outcome:
    standard = typescript.STANDARD_POLICY
    held = schemas.staged(
        DECODERS,
        want=partial(standard_wanted, asked, standard=standard, found=texts),
    )
    return ok(standard_run(asked, standard=standard, found=texts, held=held))
