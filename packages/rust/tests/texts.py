from functools import partial
from typing import Final
lazy from collections.abc import Iterable

from checks.languages.policies import standard_run, standard_wanted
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
lazy from checks.rules.repository.policy import Policy

from standards_rust.languages import payloads, rust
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
known: Final = rust.known
staged: Final = rust.staged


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
    return ok(cargo.metadata_of(metadata(text)))


def cargo_known(text: str) -> Records:
    return staged(partial(cargo_wanted, text))


def policy_run(asked: Policy, texts: OrderedMapping[str, str]) -> Outcome:
    standard = rust.STANDARD_POLICY
    held = staged(
        partial(standard_wanted, asked, standard=standard, found=texts),
    )
    return ok(standard_run(asked, standard=standard, found=texts, held=held))


def clippy_config(text: str) -> ClippyConfig:
    return ok(payloads.decode_clippy(text))


def proptest_cases(text: str | None) -> Result[int | None, Malformed]:
    return config.proptest_cases(ok(payloads.decode_cargo_config(text or "")))


def layers_run(text: str | None) -> Outcome:
    found = layering.run(metadata(text))
    assert isinstance(found, Ok)
    return found.value


def layered(text: str | None) -> Layers:
    return layering.layered(metadata(text))


def compiler_messages(text: str) -> FrozenList[CompilerMessage]:
    records = ok(cargo.cargo_records(text, records=cargo_known(text)))
    return FrozenList(tool_output.compiler_messages(records))


def api_run(
    documented: Iterable[str | None],
    exceptions: Exceptions,
    *,
    completed: RunCompletion = RunCompletion.INCOMPLETE,
) -> Outcome:
    documents = FrozenList(documented)
    return ok(
        api.run(
            documents,
            exceptions=exceptions,
            records=staged(partial(api.wanted, documents)),
            completed=completed,
        ),
    )


def cargo_records(
    lines: Iterable[str],
) -> FrozenList[Artifact | CompilerMessage]:
    text = "\n".join(lines)
    return ok(cargo.cargo_records(text, records=cargo_known(text)))


def nextest_run(report: str) -> evidence.NextestRun:
    return evidence.nextest_run(ok(decode_xml(report)))


def flaky_run(
    report: str,
    listings: OrderedMapping[str, str],
    exceptions: Exceptions,
) -> Outcome:
    return ok(
        evidence.flaky_run(
            ok(decode_xml(report)),
            listings=FrozenOrderedDict(
                (glob, payloads.decode_nextest_list(text))
                for glob, text in listings.items()
            ),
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
