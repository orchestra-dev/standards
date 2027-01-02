from functools import partial
from pathlib import PurePath, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import std.result
from checks.runtime import schemas
from standards_testkit.helpers import manifests
from standards_testkit.snapshots import PolicyCases
from std.codec import Json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.result import Err, Result
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Finding, Outcome, Verdict
lazy from std.schema import Malformed

from standards_typescript.languages import typescript
from standards_typescript.rules import (
    layering,
    staleness,
    tool_config,
    tool_output,
)
from standards_typescript.rules.knip import KnipSetup, run, wanted
from standards_typescript.rules.layering import Mapped
from standards_typescript.rules.staleness import Audit
from standards_typescript.rules.tool_config import OxlintRead

DECODERS: Final = typescript.DECODERS


def refusal[T](found: Result[T, Malformed]) -> str:
    assert isinstance(found, Err)
    return found.error.message


def layer_maps(
    texts: OrderedMapping[str, str],
) -> OrderedMapping[PurePath, Result[FrozenList[Mapped], Malformed]]:
    return FrozenOrderedDict.of_pairs(
        (PurePosixPath(path), Json(FrozenList[Mapped]).parse(text))
        for path, text in texts.items()
    )


def mutation_exclusions(
    texts: OrderedMapping[str, str],
) -> Result[FrozenList[str], Malformed]:
    return tool_config.mutation_exclusions(layer_maps(texts))


def oxlint_read(texts: OrderedMapping[str, str]) -> OxlintRead:
    declared = manifests(
        FrozenOrderedDict.of_pairs(
            (path, text)
            for path, text in texts.items()
            if path.endswith("package.json")
        ),
    )
    return OxlintRead(
        texts=FrozenOrderedDict.of_pairs(
            (PurePosixPath(path), text) for path, text in texts.items()
        ),
        manifests=FrozenOrderedDict.of_pairs(declared.items()),
    )


def oxlint(text: str, status: int) -> Result[Outcome, Malformed]:
    return tool_output.oxlint(typescript.decoded_oxlint(text), status=status)


def knip(text: str, status: int = 0) -> Result[Outcome, Malformed]:
    return tool_output.knip(typescript.decoded_knip(text), status=status)


def reported_findings(verdict: Verdict) -> FrozenList[Finding]:
    return verdict.findings


@std.result.do
def vitest_report(
    text: str | None,
    root: PurePath,
) -> std.result.Steps[FrozenList[Finding], Malformed]:
    verdict = yield from typescript.vitest_verdict(text, root=root, status=1)
    return reported_findings(verdict)


def layers_of(
    files: Iterable[str],
    texts: OrderedMapping[str, str],
    *,
    listing_kind: layering.LayerListing = layering.LayerListing.ALL,
) -> Result[Outcome, Malformed]:
    return layering.run(
        map(PurePosixPath, files),
        manifests=manifests(texts),
        listing_kind=listing_kind,
    )


def knip_run(
    setup: KnipSetup,
    texts: OrderedMapping[str, str],
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    found = FrozenOrderedDict.of_pairs(
        (PurePosixPath(path), text) for path, text in texts.items()
    )
    records = schemas.staged(DECODERS, want=partial(wanted, found))
    return run(
        setup,
        texts=found,
        exceptions=exceptions,
        records=records,
    )


def audit(report: str, scope: str) -> Audit:
    return Audit(
        report=typescript.read_lint_report(report),
        scope=FrozenOrderedSet.of(typescript.listed_paths(scope)),
    )


def stale_knip(
    reports: Iterable[str],
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    decoded = FrozenList.of(map(typescript.decoded_knip, reports))
    return staleness.knip(
        decoded,
        exceptions=exceptions,
    )


policy_run: Final = PolicyCases(standard=typescript.STANDARD_POLICY)
