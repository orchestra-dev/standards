from ast import dump, parse
from pathlib import Path, PurePosixPath
from sys import executable
from typing import Final, final
lazy from collections.abc import Iterator

from checks.base import imports
from checks.base.exceptions import RULES
from checks.base.guidance import Guided, Reach, Topic
from checks.base.values import Passed, Verdict
from checks.cli import host
from checks.languages import rule_files, skills
from checks.languages.judging import text_of
from checks.runtime.adapters import completed
from checks.runtime.fixing import fixed
from checks.runtime.process import SUBPROCESSES
from checks.runtime.schemas import decode_definition
from standards_testkit import shells
from standards_testkit.helpers import STANDARDS, ok
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import held, tracked, tracked_project, write
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    duplicates,
)
from std.record import record
lazy from checks.base.values import Finding
lazy from checks.plan.declaration import Check, Context
lazy from std.collections import OrderedMapping, OrderedSet

from standards_python.languages import python
from standards_python.rules.catalog import (
    ACQUIRE_IN_WITH,
    COLLECTION_PIPELINE,
    COMPOSE_FORWARDED_STEPS,
    DEPENDENT_COMMANDS,
    DIRECT_IO,
    ENUM_MEMBER_SET,
    HOST_FILESYSTEM_PATH,
    IGNORED_COMPREHENSION,
    NESTED_CALLS,
    NESTED_EFFECT_RUN,
    RETRY_WITH_SCHEDULE,
    SPECIALISE_THE_CALL,
    UTF8_JSON,
)
from tests.cases import CASES
from tests.remedies import (
    ABSENCE_PIPELINE,
    CHECKED_JSON,
    CHECKED_POSITION,
    CHECKS,
    COLLECTED_PAYLOADS,
    COMPOSED_COMMANDS,
    COMPOSED_PRICE,
    COMPOSED_WORK,
    DECODED_PAYLOADS,
    EMITTED_VALUES,
    FILE_STEPS,
    FORWARDED_PRICE,
    LANGUAGE_TRAITS,
    MANAGED,
    NESTED_ABSENCE,
    ORDERED_ARGUMENTS,
    POLLING,
    PROJECT,
    QUEUE,
    QUEUE_AFTER,
    QUEUE_BEFORE,
    REWRITES,
    SCHEDULED,
    SCOPED_DATABASE,
    rule_path,
)

LAZY_IMPORT: Final = "lazy-import"
CORE_GUARDS: Final = FrozenOrderedSet((
    "double-guard-same-value",
    "else-is-a-guard",
    "lambda-generator-throw",
))


def shipped_rules() -> Iterator[Path]:
    teaching = python.teaching(STANDARDS.as_posix())
    return rule_files.configured_files((
        *teaching.configs,
        *teaching.core_configs,
    ))


def has_fix(path: Path) -> bool:
    definition = decode_definition(text_of(path))
    return "fix" in ok(definition)


def fix_rules() -> OrderedSet[str]:
    return FrozenOrderedSet(
        path.stem for path in shipped_rules() if has_fix(path)
    )


def test_every_shipped_python_rewrite_has_a_project_example() -> None:
    assert fix_rules() == FrozenOrderedSet(example.rule for example in REWRITES)


@final
@record
class Example:
    rule: str
    code: str


def catalog_examples() -> Iterator[tuple[str, Example]]:
    teaching = python.teaching(STANDARDS.as_posix())
    for configs, reach in skills.reaches(teaching):
        for path in rule_files.configured_files(configs):
            rule = rule_files.rule_source(path, language="python", reach=reach)
            assert rule is not None, path
            assert isinstance(rule.guide, Guided), rule.rule
            assert rule.passing is not None, rule.rule
            assert rule.passing.code.strip(), rule.rule
            filename = (
                f"tests/test_{rule.rule.replace('-', '_')}.py"
                if rule.guide.topic is Topic.TESTS
                else rule_path(
                    rule.rule,
                    reach=Reach.CORE if rule.rule in CORE_GUARDS else reach,
                )
            )
            yield filename, Example(rule=rule.rule, code=rule.passing.code)


def passing_examples() -> OrderedMapping[str, Example]:
    examples = FrozenList((
        *catalog_examples(),
        (
            rule_path(IGNORED_COMPREHENSION),
            Example(rule=IGNORED_COMPREHENSION, code=EMITTED_VALUES),
        ),
        (
            rule_path(DEPENDENT_COMMANDS),
            Example(rule=DEPENDENT_COMMANDS, code=COMPOSED_COMMANDS),
        ),
        (rule_path(UTF8_JSON), Example(rule=UTF8_JSON, code=CHECKED_JSON)),
        (
            rule_path("ordered-arguments"),
            Example(rule="IMM006", code=ORDERED_ARGUMENTS),
        ),
        (
            rule_path(NESTED_CALLS),
            Example(rule=NESTED_CALLS, code=ABSENCE_PIPELINE),
        ),
        (
            rule_path(COLLECTION_PIPELINE),
            Example(rule=COLLECTION_PIPELINE, code=DECODED_PAYLOADS),
        ),
        (
            rule_path(COMPOSE_FORWARDED_STEPS),
            Example(rule=COMPOSE_FORWARDED_STEPS, code=COMPOSED_PRICE),
        ),
        (
            rule_path(RETRY_WITH_SCHEDULE),
            Example(rule=RETRY_WITH_SCHEDULE, code=SCHEDULED),
        ),
        (
            rule_path(HOST_FILESYSTEM_PATH),
            Example(rule=HOST_FILESYSTEM_PATH, code=FILE_STEPS),
        ),
        (
            rule_path(DIRECT_IO),
            Example(rule=DIRECT_IO, code=SCOPED_DATABASE),
        ),
        (
            rule_path(ACQUIRE_IN_WITH),
            Example(rule=ACQUIRE_IN_WITH, code=MANAGED),
        ),
        (
            rule_path(NESTED_EFFECT_RUN),
            Example(rule=NESTED_EFFECT_RUN, code=COMPOSED_WORK),
        ),
        (
            rule_path(ENUM_MEMBER_SET),
            Example(rule=ENUM_MEMBER_SET, code=LANGUAGE_TRAITS),
        ),
        (
            rule_path(SPECIALISE_THE_CALL),
            Example(
                rule=SPECIALISE_THE_CALL,
                code=QUEUE.replace(QUEUE_BEFORE, QUEUE_AFTER),
            ),
        ),
        (
            rule_path("checked-position", reach=Reach.CORE),
            Example(
                rule="IMM007",
                code=CHECKED_POSITION,
            ),
        ),
        (
            rule_path(LAZY_IMPORT, reach=Reach.CORE),
            Example(
                rule="TID251",
                code=catalog_pass(),
            ),
        ),
    ))
    assert not duplicates((path for path, _ in examples), at_most=1)
    assert not duplicates((example.rule for _, example in examples), at_most=1)
    return FrozenOrderedDict(examples)


def catalog_pass() -> str:
    (case,) = (
        case
        for case in CASES
        if case.record == LAZY_IMPORT and not case.findings
    )
    (source,) = case.files.values()
    return source


def conflict(
    found: Finding,
    *,
    producers: OrderedMapping[str, str],
) -> str:
    producer = producers.get(str(found.path), "remedy project")
    return f"{producer} → {found.rule} at {found.path}:{found.line}: {found.message}"


def assert_typed(
    given: Context,
    *,
    producers: OrderedMapping[str, str],
) -> None:
    files = FrozenList(map(PurePosixPath, producers))
    checking = python.type_checked(
        given,
        check="types",
        prefix="",
        files=files,
        interpreter=executable,
    )
    status = completed(checking)
    assert isinstance(status, int), status
    findings = ok(python.type_report(given))
    assert not findings, "\n".join(
        conflict(found, producers=producers) for found in findings
    )
    assert status == 0, held(given.logs / "types.log")


def rejections(
    check: Check,
    *,
    given: Context,
    producers: OrderedMapping[str, str],
) -> Iterator[str]:
    verdict = ran(check, given=given)
    if verdict.status == Passed():
        return
    if not verdict.findings:
        log = held(given.logs / f"{check.name}.log")
        yield f"remedy project → {check.name}: {verdict.status}\n{log}"
    yield from (
        conflict(found, producers=producers) for found in verdict.findings
    )


def check_project(
    given: Context,
    *,
    producers: OrderedMapping[str, str],
) -> None:
    names = FrozenOrderedSet((
        "exceptions",
        "rules",
        "lint",
        "format",
        *python.rules(given),
    ))
    refusals = FrozenList(
        line
        for check in completed(python.checks(given))
        if check.name in names
        for line in rejections(check, given=given, producers=producers)
    )
    assert not refusals, "\n".join(refusals)
    assert_typed(given, producers=producers)


def make_project(root: Path, *, examples: OrderedMapping[str, Example]) -> Path:
    interfaces = "\n".join(
        f'    "{imports.source(PurePosixPath(path)).module}",'
        for path in examples
        if path.startswith("src/")
    )
    return tracked_project(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": CHECKS,
            "pyproject.toml": PROJECT.replace("{interfaces}", interfaces),
            "dependencies/std/pyproject.toml": '[project]\nname = "std"\nversion = "0.1.0"\n',
            "src/remedies/core/__init__.py": "",
            "src/remedies/shell/__init__.py": "",
            "src/remedies/__init__.py": "",
            rule_path(SPECIALISE_THE_CALL): QUEUE,
            rule_path(RETRY_WITH_SCHEDULE): POLLING,
            rule_path(NESTED_CALLS): NESTED_ABSENCE,
            rule_path(COLLECTION_PIPELINE): COLLECTED_PAYLOADS,
            rule_path(COMPOSE_FORWARDED_STEPS): FORWARDED_PRICE,
            **FrozenOrderedDict(
                (example.path, example.source) for example in REWRITES
            ),
        }),
    )


def observed(verdict: Verdict) -> OrderedSet[tuple[str, str]]:
    return FrozenOrderedSet(
        (str(found.path), found.rule) for found in verdict.findings
    )


def apply_rewrites(given: Context, *, rules: Check) -> None:
    expected = FrozenOrderedSet(
        (example.path, example.rule) for example in REWRITES
    )
    assert expected <= observed(ran(rules, given=given))
    shell = shells.shell(
        given.project, tools=given.tools, environment=given.environment
    )
    done = fixed(host(shell, pins=given.pins), context=given, check=rules)
    assert done.verdict.status == Passed(), done.log
    assert FrozenOrderedSet(done.changed) == FrozenOrderedSet(
        example.path for example in REWRITES
    )


def assert_rewrites(
    project: Path,
    *,
    examples: OrderedMapping[str, str],
) -> None:
    for example in REWRITES:
        source = (project / example.path).read_text(encoding="utf-8")
        assert source == example.expected, example.rule
        catalogued = examples.get(example.rule)
        assert catalogued is not None, example.rule
        assert dump(parse(source)) == dump(parse(catalogued)), example.rule


def test_python_remedies_pass_the_assembled_rule_checks(tmp_path: Path) -> None:
    examples = passing_examples()
    root = make_project(tmp_path / "project", examples=examples)
    given = shells.real(root, tools=SUBPROCESSES)
    checks = completed(python.checks(given))
    (symbols,) = (check for check in checks if check.name == "symbol-rules")
    (rules,) = (check for check in checks if check.name == RULES)
    expected = FrozenOrderedSet((
        (rule_path(SPECIALISE_THE_CALL), SPECIALISE_THE_CALL),
        (rule_path(RETRY_WITH_SCHEDULE), RETRY_WITH_SCHEDULE),
        (rule_path(NESTED_CALLS), NESTED_CALLS),
        (rule_path(COLLECTION_PIPELINE), COLLECTION_PIPELINE),
        (rule_path(COMPOSE_FORWARDED_STEPS), COMPOSE_FORWARDED_STEPS),
    ))
    assert observed(ran(symbols, given=given)) == expected
    apply_rewrites(given, rules=rules)
    rewritten = FrozenOrderedSet(example.path for example in REWRITES)
    assert rewritten <= FrozenOrderedSet(examples)
    write(
        root,
        files=FrozenOrderedDict(
            (path, example.code)
            for path, example in examples.items()
            if path not in rewritten
        ),
    )
    tracked(root)
    check_project(
        shells.real(root, tools=SUBPROCESSES),
        producers=FrozenOrderedDict(
            (path, example.rule) for path, example in examples.items()
        ),
    )
    assert_rewrites(
        root,
        examples=FrozenOrderedDict(
            (example.rule, example.code) for example in examples.values()
        ),
    )


def test_a_fix_preserves_extension_of_local_and_imported_typed_dicts(
    tmp_path: Path,
) -> None:
    sources = FrozenOrderedDict.of({
        "src/remedies/base.py": """\
from typing import TypedDict


class Options(TypedDict, total=False):
    addopts: str


class Local(Options):
    ini_options: str


class Leaf(TypedDict):
    label: str


class Extras(TypedDict, extra_items=str):
    name: str
""",
        "src/remedies/user.py": """\
from remedies.base import Options


class Imported(Options):
    ini_options: str
""",
    })
    project = tracked_project(tmp_path / "project", files=sources)
    given = shells.real(project, tools=SUBPROCESSES)
    (rules,) = (
        step for step in completed(python.checks(given)) if step.name == RULES
    )
    shell = shells.shell(
        project, tools=given.tools, environment=given.environment
    )
    for _ in range(2):
        sites = FrozenList(
            (row.path, row.line)
            for row in ran(rules, given=given).findings
            if row.rule == "closed-typeddict"
        )
        assert FrozenList((str(path), line) for path, line in sites) == (
            ("src/remedies/base.py", 4),
            ("src/remedies/base.py", 12),
        )
        result = fixed(host(shell, pins=given.pins), context=given, check=rules)
        assert not result.changed
        for name, source in sources.items():
            assert held(project / name) == source
