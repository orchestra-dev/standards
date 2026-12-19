from ast import dump, parse
from pathlib import Path
from typing import Final, NotRequired, TypedDict
lazy from collections.abc import Iterator

from checks.base.exceptions import RULES
from checks.base.values import Passed, Verdict
from checks.cli import host
from checks.languages import skills
from checks.runtime.decoder import decode_yaml
from checks.runtime.fixing import fixed
from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.helpers import STANDARDS, ok
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import held, tracked, tracked_project, write
from std.codec import json
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from checks.plan.declaration import Check, Context
lazy from std.collections import OrderedMapping, OrderedSet

from standards_python.languages import python
from standards_python.rules.catalog import SPECIALISE_THE_CALL
from tests.cases import CASES
from tests.remedies import (
    CHECKED_POSITION,
    CHECKS,
    GET_THEN_NONE,
    PROJECT,
    QUEUE,
    QUEUE_AFTER,
    QUEUE_BEFORE,
    REWRITES,
    rule_path,
)

CATALOG_EXAMPLES: Final = FrozenOrderedSet((
    "closed-typeddict",
    "declarations-are-final",
    GET_THEN_NONE,
))
LAZY_IMPORT: Final = "lazy-import"


class RuleFix(TypedDict, extra_items=json.Value):
    fix: NotRequired[json.Value]


def shipped_rules() -> Iterator[Path]:
    teaching = python.teaching(STANDARDS.as_posix())
    return skills.rule_files((*teaching.configs, *teaching.core_configs))


def fix_rules() -> OrderedSet[str]:
    return FrozenOrderedSet(
        path.stem
        for path in shipped_rules()
        if "fix" in ok(decode_yaml(skills.text_of(path), RuleFix))
    )


def test_every_shipped_python_rewrite_has_a_project_example() -> None:
    assert fix_rules() == FrozenOrderedSet(example.rule for example in REWRITES)


def catalog_examples() -> OrderedMapping[str, str]:
    return FrozenOrderedDict(
        (path.stem, example.code)
        for path in shipped_rules()
        if path.stem in CATALOG_EXAMPLES
        if (example := skills.first(skills.cases_of(path).get("valid")))
        is not None
    )


def catalog_pass() -> str:
    (case,) = (
        case
        for case in CASES
        if case.record == LAZY_IMPORT and not case.findings
    )
    (source,) = case.files.values()
    return source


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
        f"{producers.get(str(found.path), 'remedy project')} → {found.rule} at {found.path}:{found.line}: {found.message}"
        for found in verdict.findings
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
        for check in python.checks(given)
        if check.name in names
        for line in rejections(check, given=given, producers=producers)
    )
    assert not refusals, "\n".join(refusals)


def make_project(root: Path) -> Path:
    return tracked_project(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": CHECKS,
            "pyproject.toml": PROJECT,
            "src/remedies/__init__.py": "",
            rule_path(SPECIALISE_THE_CALL): QUEUE,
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
        match examples.get(example.rule):
            case str() as catalogued:
                assert dump(parse(source)) == dump(parse(catalogued)), (
                    example.rule
                )
            case _:
                pass


def test_python_remedies_pass_the_assembled_rule_checks(tmp_path: Path) -> None:
    root = make_project(tmp_path / "project")
    given = shells.real(root, tools=SUBPROCESSES)
    checks = python.checks(given)
    (symbols,) = (check for check in checks if check.name == "symbol-rules")
    (rules,) = (check for check in checks if check.name == RULES)
    expected = FrozenOrderedSet((
        (rule_path(SPECIALISE_THE_CALL), SPECIALISE_THE_CALL),
    ))
    assert observed(ran(symbols, given=given)) == expected
    examples = catalog_examples()
    assert FrozenOrderedSet(examples) == CATALOG_EXAMPLES
    lookup_example = examples.get(GET_THEN_NONE, "")
    assert lookup_example.strip()
    apply_rewrites(given, rules=rules)
    write(
        root,
        files=FrozenOrderedDict.of({
            rule_path(SPECIALISE_THE_CALL): QUEUE.replace(
                QUEUE_BEFORE, QUEUE_AFTER
            ),
            rule_path(GET_THEN_NONE): lookup_example,
            rule_path("checked-position"): CHECKED_POSITION,
            rule_path("closed-typeddict"): examples.get("closed-typeddict", ""),
            rule_path(LAZY_IMPORT): catalog_pass(),
        }),
    )
    tracked(root)
    check_project(
        shells.real(root, tools=SUBPROCESSES),
        producers=FrozenOrderedDict.of({
            **FrozenOrderedDict(
                (example.path, example.rule) for example in REWRITES
            ),
            rule_path(SPECIALISE_THE_CALL): SPECIALISE_THE_CALL,
            rule_path(GET_THEN_NONE): GET_THEN_NONE,
            rule_path("checked-position"): "IMM007",
            rule_path("closed-typeddict"): "closed-typeddict",
            rule_path(LAZY_IMPORT): "TID251",
        }),
    )
    assert_rewrites(root, examples=examples)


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
    (rules,) = (step for step in python.checks(given) if step.name == RULES)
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
