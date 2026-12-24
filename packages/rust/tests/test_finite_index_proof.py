from dataclasses import replace
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Final

from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok

from standards_rust.languages import finite_index_proof
from standards_rust.languages.resolved_rules import adjusted, current_policy
from standards_rust.rules.resolved import (
    Diagnostic,
    Report,
    Site,
    Target,
    TargetKind,
)

SOURCE: Final = "fn sample(a: [u8; 2], k: usize) -> u8 { a[k] }\n"
DIGEST: Final = "sha256=" + sha256(SOURCE.encode()).hexdigest()


def index_at(path: PurePosixPath) -> Site:
    first = SOURCE.index("a[k]")
    return Site(
        path=path,
        line=1,
        column=first + 1,
        byte_column=first,
        end_line=1,
        end_column=first + 5,
        end_byte_column=first + 4,
    )


def evidence(site: Site, *, profile: TargetKind) -> Report:
    fallback = Diagnostic(
        site=site,
        rule=finite_index_proof.INDEX,
        owner="sample",
        message="partial",
    )
    proof = Diagnostic(
        site=site,
        rule=finite_index_proof.PROOF,
        owner="sample",
        message=f"{DIGEST}|map|scalar|1|2",
    )
    return Report(
        target=Target(
            manifest=site.path.parent / "Cargo.toml",
            source=site.path,
            profile=profile,
            features=FrozenList(),
        ),
        package="sample",
        platform="native",
        files=FrozenList((site.path,)),
        findings=FrozenList((fallback, proof)),
        allowed_macros=FrozenList(),
    )


def test_finite_index_requires_exact_unanimous_current_facts() -> None:
    site = index_at(PurePosixPath("/workspace/src/lib.rs"))
    build = evidence(site, profile=TargetKind.BUILD)
    test = evidence(site, profile=TargetKind.TEST)
    digests = FrozenOrderedDict(((site.path, DIGEST),))
    fallback, proof = test.findings
    assert set(
        finite_index_proof.confirmed(FrozenList((build, test)), digests=digests)
    ) == {site}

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


def test_finite_index_keeps_other_checks_and_rejects_changed_source(
    tmp_path: Path,
) -> None:
    file = tmp_path / "lib.rs"
    _ = file.write_text(SOURCE)
    site = index_at(PurePosixPath(file))
    report = evidence(site, profile=TargetKind.BUILD)
    project = PurePosixPath(tmp_path)
    unrelated = Match(
        path=PurePosixPath("lib.rs"),
        line=1,
        column=0,
        rule="field-position",
        message="name the position",
        item=UNNAMED,
    )
    rows = FrozenList((unrelated,))
    fresh = adjusted(
        rows,
        reports=FrozenList((report,)),
        project=project,
        codecs=FrozenList(),
        index_digests=FrozenOrderedDict(((site.path, DIGEST),)),
    )
    assert fresh == rows
    policy = current_policy(
        FrozenList((report,)),
        project=project,
        codecs=FrozenList(),
        sources=FrozenOrderedDict(((site.path, SOURCE),)),
    )
    _ = file.write_text(SOURCE + "\n")
    changed = policy > runtime.run(core_limit=1)
    assert isinstance(changed, Ok)
    assert {row.rule for row in changed.value.adjusted(rows)} == {
        unrelated.rule,
        finite_index_proof.INDEX,
    }
