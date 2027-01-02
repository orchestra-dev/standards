from pathlib import Path, PurePosixPath

from standards_testkit.helpers import NO_REPOSITORY, PINS, STANDARDS, ok
from standards_testkit.shells import log
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
)
from std.result import Err, Ok
from std.schema import Malformed

from checks.base.values import Failed, Outcome, Reason, Verdict
from checks.languages.judging import accepted, readable_texts
from checks.plan.declaration import (
    Context,
)


def test_readable_texts_keeps_relative_path_keys(tmp_path: Path) -> None:
    guide = PurePosixPath("docs") / "guide.md"
    (tmp_path / guide.parent).mkdir()
    _ = (tmp_path / guide).write_bytes(b"hello\r\n")
    result = readable_texts(
        tmp_path, paths=(guide, PurePosixPath("absent.md"), guide)
    )
    assert ok(result) == FrozenOrderedDict.of({guide: "hello\n"})


def test_accepted_passes_a_clean_outcome_and_tells_a_failed_one(
    tmp_path: Path,
) -> None:
    given = Context(
        project=tmp_path,
        standards=STANDARDS,
        pins=PINS,
        snapshot=NO_REPOSITORY,
        logs=tmp_path,
    )
    clean = Outcome(
        lines=FrozenList("ok"),
        writes=FrozenOrderedDict.of({"o.txt": "x"}),
    )

    def clean_outcome() -> Ok[Outcome]:
        return Ok(clean)

    def failed_outcome() -> Ok[Outcome]:
        return Ok(Outcome(lines=FrozenList("bad"), status=1))

    accepting = given >> accepted(check="lint", judge=clean_outcome)
    assert (accepting > runtime.run) == Ok(clean)
    assert (tmp_path / "o.txt").read_text(encoding="utf-8") == "x"
    failing = given >> accepted(check="lint", judge=failed_outcome)
    assert (failing > runtime.run) == Err(Verdict(status=Failed()))
    assert log(given, check="lint") == "bad\n"


def test_a_malformed_record_fails_the_check_with_its_message(
    tmp_path: Path,
) -> None:
    given = Context(
        project=tmp_path,
        standards=STANDARDS,
        pins=PINS,
        snapshot=NO_REPOSITORY,
        logs=tmp_path,
    )

    def malformed() -> Err[Malformed]:
        return Err(Malformed(message="a.json: bad"))

    failing = given >> accepted(check="lint", judge=malformed)
    assert (failing > runtime.run) == Err(
        Verdict(status=Failed(reason=Reason(text="a.json: bad")))
    )
    assert log(given, check="lint") == "lint: a.json: bad\n"
