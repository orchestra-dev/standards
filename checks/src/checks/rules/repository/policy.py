import re
from pathlib import PurePosixPath
from re import Match
from typing import Final, final, override
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import amend, field, stateful, to
from std.result import Ok
lazy from std.collections import OrderedMapping, OrderedSet

from checks.base import ast_grep, values
from checks.base.catalog import validate
from checks.base.comments import ParseStatus
from checks.base.exceptions import (
    COMMENT,
    EXCEPTION_DOCUMENT,
    EXCEPTIONS,
    RECORD_FORMAT,
    RULES,
    Exceptions,
    Issue,
    RuleKey,
    load,
    rule_definitions,
    rule_files,
    rule_wanted,
)
from checks.base.git_index import project_ignored
from checks.base.items import UNNAMED
from checks.base.schema import Records, Wanted, recorded, sought
from checks.base.sides import is_data
from checks.base.stale import Finding, issue_line, stale_exceptions
from checks.base.values import Outcome, summarized
from checks.rules.repository.drift import Configuration, Snapshot
from checks.rules.repository.suppressions import used_attributes
lazy from checks.base import git_index
lazy from checks.base.comments import Source

EXCEPTIONS_PATH: Final = EXCEPTIONS.as_posix()
DEBUG_TAG: Final = re.compile(r"\[DEBUG-[^\s\[\]]{4}\]")


def is_source(configuration: Configuration, *, file: PurePosixPath) -> bool:
    extensions = FrozenList.of(configuration.extensions)
    return file.as_posix().endswith(extensions) and not is_data(file)


def project_paths(
    configuration: Configuration,
    *,
    files: Iterable[PurePosixPath],
) -> OrderedSet[PurePosixPath]:
    return FrozenOrderedSet(
        EXCEPTIONS,
        *map(PurePosixPath, configuration.project),
        *(file for file in files if is_source(configuration, file=file)),
    )


@final
@stateful
class Policy:
    configuration: Configuration
    standards: str
    files: FrozenList[PurePosixPath]
    resolved: FrozenOrderedDict[str, str] = field(
        default_factory=FrozenOrderedDict,
    )
    ignored: FrozenList[str] = field(default_factory=FrozenList)

    def _values(self) -> FrozenList[object]:
        return FrozenList(
            self.configuration,
            self.standards,
            self.files,
            self.resolved,
            self.ignored,
        )

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Policy):
            return self._values() == other._values()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._values())


def asked(
    configuration: Configuration,
    *,
    standards: str,
    files: Iterable[PurePosixPath],
    resolved: OrderedMapping[str, str] | None,
    taken: git_index.Taken,
) -> Policy:
    return Policy(
        configuration=configuration,
        standards=standards,
        files=FrozenList.of(files),
        resolved=FrozenOrderedDict.of_pairs(
            resolved.items() if resolved is not None else ()
        ),
        ignored=FrozenList.of(project_ignored(taken.value))
        if isinstance(taken, Ok)
        else FrozenList(),
    )


def shared_path(policy: Policy, *, path: PurePosixPath) -> PurePosixPath:
    return PurePosixPath(policy.configuration.home or policy.standards) / path


def snapshot_of(
    policy: Policy,
    *,
    texts: OrderedMapping[str, str],
    records: Records,
) -> Snapshot:
    project = FrozenOrderedDict.of_pairs(
        (path.as_posix(), text)
        for path in project_paths(policy.configuration, files=policy.files)
        if (text := texts.get(path.as_posix())) is not None
    )
    shared = FrozenOrderedDict.of_pairs(
        (path, text)
        for path in policy.configuration.standards
        for text in (
            texts.get(shared_path(policy, path=PurePosixPath(path)).as_posix()),
        )
        if text is not None
    )
    resolved = FrozenOrderedDict.of_pairs(
        (config, text)
        for config, file in policy.resolved.items()
        for text in (texts.get(file),)
        if text is not None
    )
    return Snapshot(
        files=policy.files,
        project=project,
        standards=shared,
        resolved=resolved,
        records=records,
    )


def definition_files(
    policy: Policy,
    *,
    exceptions: Exceptions,
) -> OrderedMapping[str, RuleKey]:
    banned = FrozenList.of(
        entry.rule
        for entry in exceptions.entries
        if policy.configuration.rules.kind(entry.rule) == RULES
    )
    return rule_files(
        FrozenList(
            *(
                shared_path(policy, path=PurePosixPath(folder)).as_posix()
                for folder in policy.configuration.rule_folders
            ),
            *FrozenOrderedSet.of(
                rule.parent.as_posix()
                for rule in ast_grep.rules(policy.files).configs
            ),
        ),
        banned=banned,
    )


def paths(
    policy: Policy,
    *,
    exceptions: Exceptions,
) -> FrozenList[PurePosixPath]:
    shared = (
        shared_path(policy, path=PurePosixPath(path))
        for path in policy.configuration.standards
    )
    return FrozenList(
        *project_paths(policy.configuration, files=policy.files),
        *shared,
        *map(PurePosixPath, policy.resolved.values()),
        *map(PurePosixPath, definition_files(policy, exceptions=exceptions)),
    )


def ignored(policy: Policy) -> Iterator[Issue]:
    return (
        Issue(
            location=path,
            message=(
                "git ignores this tracked file, which hides it from the checks;"
                " fix: stop ignoring it, or remove it from git"
            ),
        )
        for path in policy.ignored
    )


def stale_drift(
    exceptions: Exceptions,
    *,
    found: Iterable[Issue],
) -> Iterator[Issue]:
    findings = FrozenList.of(found)
    return (
        Issue(
            location=f"{EXCEPTIONS} ({entry.path}, {entry.rule})",
            message="matches no drift; fix: remove the entry",
        )
        for entry in exceptions.entries
        if entry.rule.startswith("drift:")
        and not any(
            entry.covers(
                issue.rule, path=PurePosixPath(issue.location), item=UNNAMED
            )
            for issue in findings
        )
    )


def debug_tag_issues(sources: OrderedMapping[str, Source]) -> Iterator[Issue]:
    yield from (
        Issue(
            location=f"{file}:{line}",
            message=f"leftover debug tag {tag.group()}; fix: remove the temporary instrumentation",
        )
        for file, source in sources.items()
        for line, tag in debug_tags(source.text)
    )


def debug_tags(source: str) -> Iterator[tuple[int, Match[str]]]:
    return (
        (line, tag)
        for line, text in enumerate(source.splitlines(), start=1)
        for tag in DEBUG_TAG.finditer(text)
    )


def parsed_whole(
    sources: OrderedMapping[str, Source],
    *,
    path: PurePosixPath,
) -> bool:
    source = sources.get(path.as_posix())
    return source is not None and source.parse_status is ParseStatus.COMPLETE


def source_path(issue: Issue) -> PurePosixPath:
    path, _, _ = issue.location.rpartition(":")
    return PurePosixPath(path)


def found_in(issue: Issue) -> values.Finding:
    path, _, line = issue.location.rpartition(":")
    if not line.isdecimal():
        return values.Finding(
            rule=issue.rule,
            message=issue.message,
            path=PurePosixPath(issue.location),
        )
    return values.Finding(
        rule=issue.rule,
        message=issue.message,
        path=PurePosixPath(path),
        line=int(line),
    )


def exceptions_of(
    texts: OrderedMapping[str, str],
    *,
    records: Records,
) -> Exceptions:
    document = recorded(
        records, schema=EXCEPTION_DOCUMENT, source=texts.get(EXCEPTIONS_PATH)
    )
    return load(document)


def wanted(
    policy: Policy,
    *,
    texts: OrderedMapping[str, str],
    records: Records,
    configured: Iterable[Wanted],
) -> FrozenList[Wanted]:
    source = texts.get(EXCEPTIONS_PATH)
    document = FrozenList.of(sought(EXCEPTION_DOCUMENT, source))
    asked = document + FrozenList.of(configured)
    if not all(item in records for item in document):
        return asked
    exceptions = exceptions_of(texts, records=records)
    definitions = definition_files(policy, exceptions=exceptions)
    return asked + FrozenList.of(rule_wanted(definitions, texts=texts))


@final
@stateful
class Judged:
    drifted: FrozenList[Issue]
    parsed: OrderedMapping[str, Source]
    sourced: FrozenList[Issue]
    suppressed: FrozenList[Issue]


def run(
    policy: Policy,
    *,
    texts: OrderedMapping[str, str],
    records: Records,
    judged: Judged,
) -> Outcome:
    found, sources = judged.drifted, judged.parsed
    exceptions = exceptions_of(texts, records=records)
    attributes = used_attributes(sources)
    drifted = FrozenList.of(
        issue
        for issue in found
        if not exceptions.covers(
            issue.rule, path=PurePosixPath(issue.location), item=UNNAMED
        )
    )
    defined = rule_definitions(
        definition_files(policy, exceptions=exceptions),
        texts=texts,
        records=records,
    )
    source_issues = FrozenList(*judged.sourced, *debug_tag_issues(sources))
    files = FrozenList.of(map(str, policy.files))
    unchecked = FrozenList.of(
        path
        for path in policy.files
        if is_source(policy.configuration, file=path)
        and not parsed_whole(sources, path=path)
    )
    raw = FrozenList.of(
        Finding(
            path=source_path(issue),
            rule=issue.rule,
            item=UNNAMED,
        )
        for issue in source_issues
        if issue.rule
    )
    issues = (
        *validate(
            policy.configuration.rules,
            exceptions=exceptions,
            files=files,
            attributes=attributes,
            defined=defined,
        ),
        *stale_drift(exceptions, found=found),
        *judged.suppressed,
        *(
            issue
            for issue in source_issues
            if not issue.rule
            or not exceptions.covers(
                issue.rule,
                path=source_path(issue),
                item=UNNAMED,
            )
        ),
        *stale_exceptions(
            FrozenList.of(
                entry
                for entry in exceptions.entries
                if entry.rule in {COMMENT, RECORD_FORMAT}
                and any(
                    entry.path.matches(PurePosixPath(path)) for path in sources
                )
            ),
            found=raw,
            unchecked=unchecked,
        ),
        *drifted,
        *ignored(policy),
    )
    lines = FrozenList.of(map(issue_line, issues))
    return amend(
        summarized(lines),
        to(
            Outcome,
            findings=FrozenList.of(
                found_in(issue) for issue in issues if issue.rule
            ),
        ),
    )
