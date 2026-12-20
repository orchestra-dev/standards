from functools import partial
from typing import Final
lazy from collections.abc import Iterable

from checks.runtime.markup import decode_xml
from pydantic import TypeAdapter, ValidationError
from standards_testkit.helpers import ok
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)
from std.result import Ok, Result, catching
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.schema import Records
lazy from checks.base.values import Outcome

from standards_rust.languages import payloads
from standards_rust.rules import (
    api,
    cargo,
    config,
    evidence,
    layering,
    tool_output,
)
from standards_rust.rules.cargo import (
    Artifact,
    CargoMetadata,
    MetadataPayload,
    cargo_wanted,
)
from standards_rust.rules.core_crates import CoreRun
from standards_rust.rules.evidence import MutantsRun
from standards_rust.rules.verdicts import RunCompletion
lazy from standards_rust.rules.cargo import CompilerMessage
lazy from standards_rust.rules.clippy import ClippyConfig
lazy from standards_rust.rules.layering import Layers

DECODERS: Final = payloads.DECODERS


CARGO_METADATA: Final = TypeAdapter[MetadataPayload](MetadataPayload)


@catching(ValidationError)
def cargo_report(text: str) -> MetadataPayload:
    return CARGO_METADATA.validate_json(text, strict=True, extra="ignore")


def malformed_metadata(error: ValidationError) -> Malformed:
    return Malformed(message=str(error))


def metadata(text: str | None) -> Result[MetadataPayload, Malformed] | None:
    return (
        cargo_report(text).failing_as(malformed_metadata)
        if text is not None
        else None
    )


def read_metadata(text: str | None) -> CargoMetadata:
    decoded = metadata(text)
    return ok(cargo.metadata_of(decoded))


def cargo_known(text: str) -> Records:
    return payloads.staged(partial(cargo_wanted, text))


def clippy_config(text: str) -> ClippyConfig:
    return ok(payloads.decode_clippy(text))


def proptest_cases(text: str | None) -> Result[int | None, Malformed]:
    decoded = ok(payloads.decode_cargo_config(text or ""))
    return config.proptest_cases(decoded)


def layers_run(text: str | None) -> Outcome:
    found = layering.run(metadata(text))
    assert isinstance(found, Ok)
    return found.value


def layered(text: str | None) -> Layers:
    return layering.layered(metadata(text))


def compiler_messages(text: str) -> FrozenList[CompilerMessage]:
    known = cargo_known(text)
    records = ok(cargo.cargo_records(text, records=known))
    return FrozenList(tool_output.compiler_messages(records))


def api_run(
    documented: Iterable[str | None],
    exceptions: Exceptions,
    *,
    completed: RunCompletion = RunCompletion.INCOMPLETE,
) -> Outcome:
    documents = FrozenList(documented)
    records = payloads.staged(partial(api.wanted, documents))
    return ok(
        api.run(
            documents,
            exceptions=exceptions,
            records=records,
            completed=completed,
        ),
    )


def cargo_records(
    lines: Iterable[str],
) -> FrozenList[Artifact | CompilerMessage]:
    text = "\n".join(lines)
    known = cargo_known(text)
    return ok(cargo.cargo_records(text, records=known))


def nextest_run(report: str) -> evidence.NextestRun:
    parsed = ok(decode_xml(report))
    return evidence.nextest_run(parsed)


def flaky_run(
    report: str,
    listings: OrderedMapping[str, str],
    exceptions: Exceptions,
) -> Outcome:
    decoded = FrozenOrderedDict(
        (glob, payloads.decode_nextest_list(text))
        for glob, text in listings.items()
    )
    parsed = ok(decode_xml(report))
    return ok(
        evidence.flaky_run(
            parsed,
            listings=decoded,
            exceptions=exceptions,
        ),
    )


def mutants_run(mutants: str, outcomes: str | None) -> MutantsRun:
    return MutantsRun(
        mutants=payloads.decode_mutants(mutants),
        outcomes=payloads.decode_mutation_report(outcomes)
        if outcomes is not None
        else None,
    )


def core_run(
    metadata: CargoMetadata,
    diagnostics: str | None,
    *,
    completed: RunCompletion,
) -> CoreRun:
    return CoreRun(
        metadata=metadata,
        diagnostics=diagnostics,
        completed=completed,
        records=cargo_known(diagnostics or ""),
    )
