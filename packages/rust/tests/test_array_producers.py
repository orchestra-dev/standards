from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final

from checks.base.ast_grep import ByteRange, Match
from checks.base.items import UNNAMED
from std.collections import FrozenList, FrozenOrderedDict

from standards_rust.languages.resolved_rules import adjusted
from standards_rust.rules.resolved import (
    ArrayProducerEvidence,
    ArrayProducers,
    Report,
    Target,
    TargetKind,
)

PROJECT: Final = PurePosixPath("/sample")
FILE: Final = PROJECT / "src/lib.rs"
HASH: Final = (
    "b89dc040c44586e12bf184ec17375a8ae961e48e2b9d4331d1bfa8c083a7ff6a3"
)
GENERATOR: Final = ByteRange(start=20, end=54)
ESCAPE: Final = ByteRange(start=38, end=54)


def compiled(*ranges: ByteRange) -> Report:
    return Report(
        target=Target(
            manifest=PROJECT / "Cargo.toml",
            source=FILE,
            profile=TargetKind.BUILD,
            features=FrozenList(),
        ),
        package="sample",
        platform="test",
        files=FrozenList((FILE,)),
        findings=FrozenList(),
        allowed_macros=FrozenList(),
        array_producers=ArrayProducerEvidence(
            files=FrozenList((FILE,)),
            sources=FrozenList((
                ArrayProducers(
                    path=FILE, sha256=HASH, closures=FrozenList(ranges)
                ),
            )),
        ),
    )


def closure(byte_range: ByteRange) -> Match:
    return Match(
        path=FILE.relative_to(PROJECT),
        line=2,
        column=byte_range.start,
        rule="closure",
        message="a closure finding",
        item=UNNAMED,
        byte_range=byte_range,
    )


def checked(*profiles: Report) -> FrozenList[Match]:
    return adjusted(
        FrozenList((closure(GENERATOR), closure(ESCAPE))),
        reports=FrozenList(profiles),
        project=PROJECT,
        codecs=FrozenList(),
        source_hashes=FrozenOrderedDict(((FILE, HASH),)),
    )


def test_only_the_unanimously_verified_generator_is_exempt() -> None:
    assert checked(compiled(GENERATOR), compiled(GENERATOR)) == FrozenList((
        closure(ESCAPE),
    ))


def test_a_missing_or_different_compiler_range_keeps_the_findings() -> None:
    evidence = compiled(GENERATOR)
    expected = FrozenList((closure(GENERATOR), closure(ESCAPE)))
    assert checked(evidence, compiled()) == expected
    assert (
        checked(evidence, replace(evidence, array_producers=None)) == expected
    )
    assert checked(evidence, compiled(ByteRange(start=20, end=53))) == expected


def test_ambiguous_or_stale_generator_evidence_keeps_the_finding() -> None:
    expected = FrozenList((closure(GENERATOR), closure(ESCAPE)))
    assert checked(compiled(GENERATOR, GENERATOR)) == expected
    duplicate = FrozenList((closure(GENERATOR), closure(GENERATOR)))
    assert (
        adjusted(
            duplicate,
            reports=FrozenList((compiled(GENERATOR),)),
            project=PROJECT,
            codecs=FrozenList(),
            source_hashes=FrozenOrderedDict(((FILE, HASH),)),
        )
        == duplicate
    )
    assert (
        adjusted(
            expected,
            reports=FrozenList((compiled(GENERATOR),)),
            project=PROJECT,
            codecs=FrozenList(),
            source_hashes=FrozenOrderedDict(((FILE, "0" * 64),)),
        )
        == expected
    )
