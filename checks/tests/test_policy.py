import re
from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

from standards_testkit.helpers import entry, lines, load, ok, posix_paths
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.result import Err, Ok, Result
from std.schema import Malformed

from checks.base import git_index
from checks.base.catalog import Family, catalog
from checks.base.comments import Attribute, Comment, ParseStatus, Source
from checks.base.exceptions import (
    EXCEPTION_DOCUMENT,
    ExceptedSources,
    Issue,
    RuleKey,
    read_python_key,
)
from checks.base.schema import Wanted
from checks.base.values import Finding, Outcome
from checks.languages.policies import Standard, standard_run, standard_wanted
from checks.rules.repository.comment_rule import file_issues, reshaped
from checks.rules.repository.drift import Configuration, Snapshot, drift
from checks.rules.repository.policy import (
    Policy,
    asked,
    found_in,
    is_source,
    paths,
    snapshot_of,
    source_path,
    stale_drift,
)
from checks.rules.repository.record_formats import record_format_issues
from checks.rules.repository.suppressions import marker_issues
from checks.runtime import schemas
from checks.runtime.package import Readers

STD: Final = "/standards"
TOOLS: Final = FrozenOrderedDict.of({re.compile(r"# allow"): "linter"})


def numbered(text: str, prefix: str) -> Iterator[tuple[int, str]]:
    yield from (
        (number, line)
        for number, line in enumerate(text.splitlines(), 1)
        if line.startswith(prefix)
    )


def parse(_file: str, text: str) -> Source:
    return Source(
        text=text,
        comments=FrozenList(
            Comment(line=n, kind="line", text=line)
            for n, line in numbered(text, "#")
        ),
        attributes=FrozenList(
            Attribute(
                line=n,
                name="expect",
                arguments=line.removeprefix("expect"),
            )
            for n, line in numbered(text, "expect(")
        ),
        parse_status=ParseStatus.PARTIAL
        if "broken" in text
        else ParseStatus.COMPLETE,
    )


def is_suppression(comment: Comment) -> bool:
    return comment.text.startswith("# allow")


def suppressed(
    parsed: OrderedMapping[str, Source],
) -> OrderedMapping[str, FrozenList[Comment]]:
    return FrozenOrderedDict(
        (file, FrozenList(filter(is_suppression, source.comments)))
        for file, source in parsed.items()
    )


def findings(
    _snapshot: Snapshot,
    parsed: OrderedMapping[str, Source],
) -> Iterator[Issue]:
    for file, source in parsed.items():
        yield from file_issues(
            file,
            source=source,
            kept=FrozenList(filter(is_suppression, source.comments)),
            failures=FrozenOrderedDict(
                (comment, reshaped(comment, documentation="doc"))
                for comment in source.comments
            ),
        )
    yield from record_format_issues(
        FrozenOrderedDict(
            (file, FrozenList(n for n, _ in numbered(source.text, "split")))
            for file, source in parsed.items()
        ),
    )


def suppressions(excepted: ExceptedSources) -> Iterator[Issue]:
    yield from marker_issues(TOOLS, markers=suppressed(excepted.parsed))


def defined(rule: str, defined: Iterable[RuleKey]) -> bool:
    key = read_python_key(rule)
    return not isinstance(key, RuleKey) or key in defined


def drifted(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    if snapshot.project.get("tool.cfg") == snapshot.standards.get("tool.cfg"):
        return Ok(FrozenList())
    return Ok(
        FrozenList((
            drift(
                PurePosixPath("tool.cfg"),
                key="setting",
                problem="differs",
                fix="copy the standard's",
            ),
        )),
    )


def nothing_wanted(_snapshot: Snapshot) -> Iterator[Wanted]:
    return iter(())


RULES: Final = catalog(
    "fake",
    entries=(
        Family(
            kind="rules",
            statement="No banned shapes.",
            pattern=re.compile(r"[a-z-]+"),
        ),
        Family(
            kind="attribute",
            statement="No lint fires.",
            pattern=re.compile(r"lint::.+"),
        ),
    ),
    known=defined,
)
FAKE: Final = Configuration(
    extensions=FrozenList((".src",)),
    project=FrozenList(("tool.cfg",)),
    standards=FrozenList(("tool.cfg",)),
    rules=RULES,
    rule_folders=FrozenList(("rules",)),
)
STANDARD: Final = Standard(
    configuration=FAKE,
    drift=drifted,
    wanted=nothing_wanted,
    readers=Readers(parse=parse, findings=findings, suppressions=suppressions),
)
SHARED: Final = FrozenOrderedDict.of({"tool.cfg": "", f"{STD}/tool.cfg": ""})


def run(policy: Policy, texts: OrderedMapping[str, str]) -> Outcome:
    shared = FrozenOrderedDict.of({**SHARED, **texts})
    held = schemas.staged(
        schemas.DECODERS,
        want=partial(standard_wanted, policy, standard=STANDARD, found=shared),
    )
    return ok(standard_run(policy, standard=STANDARD, found=shared, held=held))


def checked(
    texts: OrderedMapping[str, str],
    files: OrderedSequence[str] | None = None,
) -> FrozenList[str]:
    listed = FrozenList(path for path in texts if path != "exceptions.toml")
    return lines(
        run(
            Policy(
                configuration=FAKE,
                standards=STD,
                files=posix_paths(files or listed),
            ),
            texts,
        ),
    )


def stale(pattern: str, rule: str) -> str:
    return f"exceptions.toml ({pattern}, {rule}): matches no finding; fix: remove the entry"


def test_a_source_is_a_file_with_a_reader_s_extension() -> None:
    assert is_source(FAKE, file=PurePosixPath("a.src"))
    assert not is_source(FAKE, file=PurePosixPath("a.go"))


def test_a_file_under_tests_data_is_no_source() -> None:
    assert not is_source(FAKE, file=PurePosixPath("tests/data/repos/a.src"))


def test_paths_list_the_project_then_the_shared_resolved_and_definition_files() -> (
    None
):
    policy = Policy(
        configuration=FAKE,
        standards=STD,
        files=posix_paths(("b.src", "README.md", "tool.cfg")),
        resolved=FrozenOrderedDict.of({"lint": "/logs/lint.json"}),
    )
    excepted = load(entry("b.src", rule="tidy"))
    assert paths(policy, exceptions=excepted) == posix_paths((
        "exceptions.toml",
        "tool.cfg",
        "b.src",
        f"{STD}/tool.cfg",
        "/logs/lint.json",
        f"{STD}/rules/tidy.yml",
    ))
    at_home = replace(
        policy,
        configuration=replace(FAKE, home="/home", rule_folders=FrozenList()),
    )
    assert paths(at_home, exceptions=excepted)[3:] == posix_paths((
        "/home/tool.cfg",
        "/logs/lint.json",
    ))


def test_a_clean_project_passes() -> None:
    assert run(
        Policy(
            configuration=FAKE, standards=STD, files=posix_paths(("a.src",))
        ),
        FrozenOrderedDict.of({"a.src": "x\n"}),
    ) == (Outcome(lines=FrozenList(("All checks passed",)), status=0))


def test_the_policy_reports_each_kind_of_problem_in_order() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": "[[exception]]\npath = 'x'\n"
        + entry("gone/**", rule="comment")
        + entry("tool.cfg", rule="drift:other"),
        "tool.cfg": "weak",
        "a.src": "# allow it\n\n# note\nsplit(',')\n",
    })
    outcome = run(
        Policy(
            configuration=FAKE,
            standards=STD,
            files=posix_paths(texts),
            ignored=FrozenList(("tool.cfg",)),
        ),
        texts,
    )
    differs = (
        "differs; fix: copy the standard's, or, if it can't apply, a"
        " `drift:setting` exception with its reason"
    )
    comment = reshaped(
        Comment(line=3, kind="line", text="# note"),
        documentation="doc",
    )
    record = (
        "[record-format] handwritten delimited file record; fix: use a codec"
        " with a declared record type"
    )
    assert lines(outcome) == (
        (
            "exceptions.toml: exception 1 needs a path, a rule and a reason;"
            " fix: give it a non-empty `path`, `rule` and `reason`"
        ),
        (
            "exceptions.toml (gone/**, comment): path matches no tracked file;"
            " fix: point the path at a tracked file, or remove the entry"
        ),
        "exceptions.toml (tool.cfg, drift:other): matches no drift; fix: remove the entry",
        (
            "a.src:1: `# allow it` silences linter; fix: change the code so"
            " linter passes, or, if the rule can't apply, an exception for that"
            " rule with its reason"
        ),
        f"a.src:3: {comment}",
        f"a.src:4: {record}",
        f"tool.cfg: {differs}",
        (
            "tool.cfg: git ignores this tracked file, which hides it from the"
            " checks; fix: stop ignoring it, or remove it from git"
        ),
        "Found 8 issues",
    )
    assert outcome.status == 1
    assert outcome.findings == (
        Finding(
            rule="comment",
            message=comment,
            path=PurePosixPath("a.src"),
            line=3,
        ),
        Finding(
            rule="record-format",
            message=record,
            path=PurePosixPath("a.src"),
            line=4,
        ),
        Finding(
            rule="drift:setting",
            message=differs,
            path=PurePosixPath("tool.cfg"),
        ),
    )


def test_exceptions_cover_findings_by_path_and_fail_when_stale() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.src", rule="comment")
        + entry("b.src", rule="record-format")
        + entry("tool.cfg", rule="drift:setting"),
        "tool.cfg": "weak",
        "a.src": "# note\n",
        "b.src": "x\n",
    })
    assert checked(texts) == (stale("b.src", "record-format"), "Found 1 issues")


def test_an_exception_for_a_source_that_does_not_parse_is_not_stale() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("*.src", rule="comment"),
        "a.src": "broken\n",
    })
    assert checked(texts, files=FrozenList(("a.src", "c.src"))) == (
        "All checks passed",
    )
    assert checked(FrozenOrderedDict.of({**texts, "a.src": "x\n"})) == (
        stale("*.src", "comment"),
        "Found 1 issues",
    )


def test_a_leftover_debug_tag_fails_in_a_source_alone() -> None:
    probe = "a1F2"
    tag = f"[DEBUG-{probe}]"
    texts = FrozenOrderedDict.of({
        "a.src": f"x [DEBUG-123]\ny {tag}\n",
        "README.md": tag,
    })
    assert checked(texts) == (
        f"a.src:2: leftover debug tag {tag}; fix: remove the temporary instrumentation",
        "Found 1 issues",
    )


def test_a_rule_exception_needs_its_definition() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.src", rule="tidy"),
        "a.src": "x\n",
    })
    unknown = (
        "exceptions.toml (a.src, tidy): unknown rule for fake; fix: name a"
        " rule the fake checks print, or remove the entry"
    )
    assert checked(texts) == (unknown, "Found 1 issues")
    defined_texts = FrozenOrderedDict.of({
        **texts,
        f"{STD}/rules/tidy.yml": "id: tidy\nrule:\n  kind: x\n",
    })
    assert run(
        Policy(
            configuration=FAKE, standards=STD, files=posix_paths(("a.src",))
        ),
        defined_texts,
    ).lines == ("All checks passed",)


def test_an_attribute_exception_needs_an_expect_of_its_lint() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.src", rule="lint::a"),
        "a.src": "expect(lint::a)\n",
    })
    assert checked(texts) == ("All checks passed",)
    assert checked(FrozenOrderedDict.of({**texts, "a.src": "x\n"})) == (
        (
            "exceptions.toml (a.src, lint::a): no matching #[expect] attribute;"
            " fix: remove the entry"
        ),
        "Found 1 issues",
    )


def test_asked_holds_the_files_resolved_outputs_and_ignored_paths() -> None:
    files = posix_paths(("a.src",))
    assert asked(
        FAKE,
        standards=STD,
        files=files,
        resolved=None,
        taken=Err(git_index.GitFailure(message="no Git repository at /work")),
    ) == Policy(configuration=FAKE, standards=STD, files=files)
    resolved = FrozenOrderedDict.of({"lint": "/logs/lint.json"})
    taken = git_index.Snapshot(
        root=Path("/work"),
        prefix="part/",
        tree="tree",
        index=FrozenList(),
        worktree=FrozenList(),
        ignored=FrozenList(("part/a.log", "other/b.log")),
    )
    assert asked(
        FAKE,
        standards=STD,
        files=files,
        resolved=resolved,
        taken=Ok(taken),
    ) == Policy(
        configuration=FAKE,
        standards=STD,
        files=files,
        resolved=resolved,
        ignored=FrozenList(("a.log",)),
    )


def test_a_snapshot_holds_the_texts_the_policy_reads_and_the_records() -> None:
    files = FrozenList(("a.src",))
    resolved = FrozenOrderedDict.of({"lint": "/logs/lint.json", "x": "/none"})
    texts = FrozenOrderedDict.of({
        "a.src": "x\n",
        "tool.cfg": "p",
        f"{STD}/tool.cfg": "s",
        "/logs/lint.json": "[]",
    })
    records = FrozenOrderedDict.of({
        Wanted(schema=EXCEPTION_DOCUMENT, text=""): object(),
    })
    taken = snapshot_of(
        Policy(
            configuration=FAKE,
            standards=STD,
            files=posix_paths(files),
            resolved=resolved,
        ),
        texts=texts,
        records=records,
    )
    assert taken == Snapshot(
        files=posix_paths(files),
        project=FrozenOrderedDict.of({"tool.cfg": "p", "a.src": "x\n"}),
        standards=FrozenOrderedDict.of({"tool.cfg": "s"}),
        resolved=FrozenOrderedDict.of({"lint": "[]"}),
        records=records,
    )
    assert taken.records is records


def test_a_finding_s_line_is_split_from_the_last_colon() -> None:
    issue = Issue(location="c:d/a.src:3", message="bad", rule="rule")
    assert source_path(issue) == "c:d/a.src"
    assert found_in(issue) == Finding(
        rule="rule",
        message="bad",
        path=PurePosixPath("c:d/a.src"),
        line=3,
    )
    assert found_in(
        Issue(location="c:d", message="bad", rule="rule"),
    ) == Finding(rule="rule", message="bad", path=PurePosixPath("c:d"))


def test_each_drift_exception_finds_its_match_in_a_one_pass_input() -> None:
    first = "drift:first"
    second = "drift:second"
    exceptions = load(
        entry("tool.cfg", rule=first) + entry("tool.cfg", rule=second)
    )
    findings = iter((
        Issue(location="tool.cfg", message="second", rule=second),
        Issue(location="tool.cfg", message="first", rule=first),
    ))
    assert FrozenList(stale_drift(exceptions, found=findings)) == ()
