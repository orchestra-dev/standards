from dataclasses import replace
from pathlib import PurePosixPath

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_rust.languages import finite_index_proof
from standards_rust.rules.resolved import TargetKind
from tests.index_reports import DIGEST, evidence, index_at


def test_finite_index_requires_exact_unanimous_current_facts() -> None:
    site = index_at(PurePosixPath("/workspace/src/lib.rs"))
    build = evidence(site, profile=TargetKind.BUILD)
    test = evidence(site, profile=TargetKind.TEST)
    digests = FrozenOrderedDict(((site.path, DIGEST),))
    fallback, proof = test.findings
    profiles = FrozenList((build, test))
    expected = FrozenOrderedSet((site,))
    assert finite_index_proof.confirmed(profiles, digests=digests) == expected

    invalid = (
        FrozenList((fallback,)),
        FrozenList((fallback, proof, proof)),
        FrozenList((
            fallback,
            replace(proof, message=f"{DIGEST}|map|scalar|1|3"),
        )),
        FrozenList((fallback, replace(proof, message=DIGEST))),
        FrozenList((fallback, replace(proof, owner="another"))),
        FrozenList((
            fallback,
            replace(
                proof,
                site=replace(site, end_byte_column=site.end_byte_column + 1),
            ),
        )),
    )
    for observations in invalid:
        reports = FrozenList((build, replace(test, findings=observations)))
        assert not finite_index_proof.confirmed(reports, digests=digests)
    assert not finite_index_proof.confirmed(
        FrozenList((build, build)), digests=digests
    )
    assert not finite_index_proof.confirmed(
        FrozenList((build, test)), digests=FrozenOrderedDict()
    )


def test_native_bounds_require_exact_valid_decimal_endpoints() -> None:
    for valid in (
        "loop|prefix|2|2",
        "map|scalar|0|1",
        "find|scalar|9|10",
        "loop|scalar|18446744073709551614|18446744073709551615",
    ):
        assert finite_index_proof.admitted(f"{DIGEST}|{valid}", digest=DIGEST)
    for invalid in (
        "loop|scalar|2|2",
        "loop|prefix|3|2",
        "find|prefix|1|2",
        "map|scalar|-1|2",
        "loop|scalar|0|18446744073709551616",
        "loop|scalar|0|100000000000000000000",
        "map|scalar|\u0660|1",
        "map|scalar||1",
    ):
        assert not finite_index_proof.admitted(
            f"{DIGEST}|{invalid}", digest=DIGEST
        )
