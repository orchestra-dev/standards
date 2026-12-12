from pathlib import Path
from typing import Final
lazy from collections.abc import Mapping

from standards_testkit.helpers import entry
from standards_testkit.shells import context
from standards_testkit.worktrees import repository, tracked, write
from std.collections import FrozenList, FrozenOrderedDict

from checks.languages.shared import repository_checks
from checks.plan.reads import named
from checks.runtime.holds import (
    Claiming,
    Opened,
    claims_of,
    files_in,
    keyed,
    opened,
)
from checks.runtime.runner import wanted_of
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Check, Context

RULES_CONFIG: Final = "ruleDirs:\n  - rules\nutilDirs:\n  - utils\n"


def unjudged(_context: Context) -> Verdict:
    raise AssertionError


def declared(name: str, *, project: Path) -> Check:
    return next(
        check
        for check in repository_checks(
            context(project), policy=unjudged, scan=unjudged
        )
        if check.name == name
    )


def code(path: str) -> bool:
    return path.endswith((".py", ".rs"))


def unit_keys(
    name: str, *, project: Path, root: Path
) -> FrozenOrderedDict[str, str]:
    tracked(root)
    keying = declared(name, project=project).keying
    found = opened(project, root=root)
    assert isinstance(found, Opened)
    files = files_in(
        found.keys.tree,
        part=found.part,
        wanted=wanted_of(keying, otherwise=code),
    )
    claims = claims_of(
        Claiming(check=name, keying=keying, checkers=FrozenList()),
        library=found,
        files=files,
        pins=FrozenOrderedDict(),
    )
    return FrozenOrderedDict(
        (named(each.unit.subject), each.key)
        for each in keyed(claims, keys=found.keys).keyed
    )


def changed(
    name: str,
    *,
    root: Path,
    edits: Mapping[str, str],
    project: Path | None = None,
) -> FrozenList[str]:
    folder = project or root
    before = unit_keys(name, project=folder, root=root)
    write(root, files=edits)
    after = unit_keys(name, project=folder, root=root)
    assert before.keys() == after.keys()
    return FrozenList(
        sorted(unit for unit, key in before.items() if after.get(unit) != key)
    )


def test_a_document_reads_the_headings_it_links_to_and_the_presence_of_the_rest(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict({
            "README.md": "[a](docs/a.md#title) [b](docs/b.md) `docs/c.md`\n",
            "docs/a.md": "# Title\n",
            "docs/b.md": "b\n",
            "docs/c.md": "c\n",
        }),
    )
    presence = changed(
        "doc-links",
        root=root,
        edits=FrozenOrderedDict({"docs/b.md": "bb\n", "docs/c.md": "cc\n"}),
    )
    headings = changed(
        "doc-links",
        root=root,
        edits=FrozenOrderedDict({"docs/a.md": "# Other\n"}),
    )
    assert (presence, headings) == (
        FrozenList(("docs/b.md", "docs/c.md")),
        FrozenList(("README.md", "docs/a.md")),
    )


def test_a_document_reads_the_glossary_that_governs_it(tmp_path: Path) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict({
            "GLOSSARY.md": "**Run**: a run.\n_Avoid_: pipeline\n",
            "docs/a.md": "a\n",
            "docs/b.md": "b\n",
        }),
    )
    own = changed(
        "glossary", root=root, edits=FrozenOrderedDict({"docs/a.md": "aa\n"})
    )
    governing = changed(
        "glossary",
        root=root,
        edits=FrozenOrderedDict({"GLOSSARY.md": "**Run**: runs.\n"}),
    )
    assert (own, governing) == (
        FrozenList(("docs/a.md",)),
        FrozenList(("GLOSSARY.md", "docs/a.md", "docs/b.md")),
    )


def test_a_workflow_reads_the_other_steps_and_only_its_own_exceptions(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict({
            ".github/workflows/a.yml": "on: push\n",
            ".github/workflows/b.yml": "on: push\n",
            "exceptions.toml": entry(
                ".github/workflows/a.yml", rule="workflows/x"
            ),
        }),
    )
    excepted = changed(
        "workflows",
        root=root,
        edits=FrozenOrderedDict({
            "exceptions.toml": entry(
                ".github/workflows/a.yml", rule="workflows/x", reason="why"
            )
        }),
    )
    step = changed(
        "workflows",
        root=root,
        edits=FrozenOrderedDict({".github/workflows/b.yml": "on: pull\n"}),
    )
    assert (excepted, step) == (
        FrozenList((".github/workflows/a.yml",)),
        FrozenList((".github/workflows/a.yml", ".github/workflows/b.yml")),
    )


def test_a_source_reads_the_rules_of_its_language_and_its_exceptions(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict({
            "lint/sgconfig.yml": RULES_CONFIG,
            "lint/rules/py.yml": "id: py\nlanguage: Python\n",
            "lint/rules/rs.yml": "id: rs\nlanguage: rust\n",
            "lint/tests/py-test.yml": "id: py\n",
            "lint/utils/shared.yml": "id: shared\n",
            "a.py": "a = 1\n",
            "b.py": "b = 1\n",
            "c.rs": "fn c() {}\n",
            "exceptions.toml": entry("a.py", rule="py"),
        }),
    )
    edits = (
        FrozenOrderedDict({
            "lint/rules/rs.yml": "id: rs\nlanguage: rust\nseverity: error\n"
        }),
        FrozenOrderedDict({"lint/tests/py-test.yml": "id: py\nvalid: []\n"}),
        FrozenOrderedDict({
            "exceptions.toml": entry("a.py", rule="py", reason="why")
        }),
        FrozenOrderedDict({
            "lint/utils/shared.yml": "id: shared\nlanguage: python\n"
        }),
    )
    assert FrozenList(
        changed("rules", root=root, edits=edit) for edit in edits
    ) == (
        FrozenList(("c.rs",)),
        FrozenList(),
        FrozenList(("a.py",)),
        FrozenList(("a.py", "b.py", "c.rs")),
    )


def test_a_rule_case_reads_its_rule_its_case_and_the_shared_files(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict({
            "lint/sgconfig.yml": RULES_CONFIG,
            "lint/rules/x.yml": "id: x\n",
            "lint/rules/y.yml": "id: y\n",
            "lint/tests/x-test.yml": "id: x\n",
        }),
    )
    case = changed(
        "rule-cases",
        root=root,
        edits=FrozenOrderedDict({
            "lint/tests/x-test.yml": "id: x\nvalid: []\n"
        }),
    )
    shared = changed(
        "rule-cases",
        root=root,
        edits=FrozenOrderedDict({"lint/sgconfig.yml": f"{RULES_CONFIG}\n"}),
    )
    assert (case, shared) == (
        FrozenList(("lint/rules/x.yml",)),
        FrozenList(("lint/rules/x.yml", "lint/rules/y.yml")),
    )


def test_the_part_checks_read_their_part_and_parts_reads_only_presence(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict({
            "part/a.py": "a = 1\n",
            "other/b.py": "b = 1\n",
        }),
    )
    project = root / "part"
    outside = FrozenOrderedDict({"other/b.py": "b = 2\n"})
    inside = FrozenOrderedDict({"part/a.py": "a = 2\n"})
    added = FrozenOrderedDict({"part/c.py": "c = 1\n"})
    assert FrozenList(
        FrozenList(
            changed(name, root=root, edits=edits, project=project)
            for edits in (outside, inside)
        )
        for name in ("exceptions", "parts")
    ) == (
        FrozenList((FrozenList(), FrozenList(("part",)))),
        FrozenList((FrozenList(), FrozenList())),
    )
    assert changed("parts", root=root, edits=added, project=project) == (
        FrozenList(("part",))
    )
