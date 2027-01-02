from functools import partial
from pathlib import Path
lazy from collections.abc import Iterable

import pygit2
from standards_testkit.fakes import Told
from standards_testkit.helpers import entry
from standards_testkit.runner import (
    FakeLanguage,
    read,
    run_fake,
    started,
    write,
)
from standards_testkit.worktrees import track
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import settled
from std.record import amend, to
from std.result import Ok

from checks.base.modules import module_name
from checks.base.values import Passed, Verdict
from checks.languages.repository import repository_checks
from checks.plan.declaration import Check, Checker, CheckWork
from checks.plan.package import Run
from checks.plan.selection import Selection
from tests.runner_data import reported_sync, unstaged
from tests.web_fixtures import web_fixture
lazy from checks.plan.declaration import Context


def mode_run(
    work: Path,
    project: Path,
    selection: Selection | None = None,
) -> Told:
    fake = FakeLanguage(declared=FrozenList(), made=FrozenList(mode))
    given = amend(
        started(work, fake=fake, selection=selection),
        to(
            Run,
            project=project,
        ),
    )
    return reported_sync(work, begun=given)


def documented_check(
    context: Context,
    *,
    name: str,
    checkers: Iterable[Checker] = (),
) -> Check:
    found = next(
        check
        for check in repository_checks(context, policy=whole, scan=scan)
        if check.name == name
    )
    return amend(found, to(Check, checkers=FrozenList.of(checkers)))


def docs_run(work: Path, *, project: Path) -> Told:
    fake = FakeLanguage(
        declared=FrozenList(),
        made=FrozenList(
            partial(documented_check, name="doc-links"),
            partial(documented_check, name="glossary"),
            partial(documented_check, name="markdown"),
        ),
    )
    begun = amend(started(work, fake=fake), to(Run, project=project))
    return reported_sync(work, begun=begun)


def docs_keys(report: Told) -> OrderedMapping[str, str | None]:
    return FrozenOrderedDict.of_pairs(
        (line.check, line.key) for line in report.checks
    )


def test_doc_links_recheck_a_renamed_python_definition(work: Path) -> None:
    project = work / "project"
    document = project / "README.md"
    module = project / "src/demo.py"
    write(document, text="# Demo\n\nUse `demo.parse`.\n")
    write(module, text="def parse(): ...\n")
    before = docs_run(work, project=project)
    assert before.status == 0

    write(module, text="def decode(): ...\n")
    changed = docs_run(work, project=project)
    [stale] = changed.of("doc-links")
    assert (changed.status, stale.status) == (1, "failed")
    assert stale.key
    assert stale.key != docs_keys(before).get("doc-links")
    assert stale.logged is not None
    assert "README.md:3: `demo.parse`" in read(Path(stale.logged.log))
    assert docs_keys(changed).get("glossary") == docs_keys(before).get(
        "glossary"
    )
    assert docs_keys(changed).get("markdown") == docs_keys(before).get(
        "markdown"
    )

    write(document, text="# Demo\n\nUse `demo.decode`.\n")
    assert docs_run(work, project=project).status == 0


def test_doc_links_follow_reexports_to_the_part_that_defines_them(
    work: Path,
) -> None:
    project = documentation_project(work)
    write(project / "README.md", text="Use `demo.Word.read()`.\n")
    write(
        project / "a/src/demo/__init__.py",
        text="from .words import Entry as Word\n",
    )
    module = project / "a/src/demo/words.py"
    write(module, text="class Entry:\n    def read(self): ...\n")
    assert docs_run(work, project=project).status == 0

    write(module, text="class Entry:\n    def fetch(self): ...\n")
    [changed] = docs_run(work, project=project).of("doc-links")
    assert changed.status == "failed"


def test_documentation_passes_survive_a_python_test_body_edit(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "README.md", text="See [the test](tests/test_app.py).\n")
    write(project / "GLOSSARY.md", text="**Check**: A named step.\n")
    test = project / "tests/test_app.py"
    write(test, text="def test_app() -> None:\n    assert 1\n")
    before = docs_run(work, project=project)
    assert before.status == 0
    assert all(line.key for line in before.checks)

    write(test, text="def test_app() -> None:\n    assert 2\n")
    after = docs_run(work, project=project)
    assert after.status == 0
    assert docs_keys(after) == docs_keys(before)
    assert all(line.status == "recorded" for line in after.checks)


def documentation_project(work: Path) -> Path:
    project = work / "project"
    write(
        project / "checks.toml",
        text=(
            '[[part]]\nlanguage = "python"\npath = "a"\n'
            '[[part]]\nlanguage = "python"\npath = "."\n'
        ),
    )
    write(project / "README.md", text="See [the child](a/README.md#title).\n")
    write(project / "GLOSSARY.md", text="**Check**: A named step.\n")
    write(project / "a/README.md", text="# Title\n")
    return project


def test_documentation_keys_follow_link_targets_across_parts(
    work: Path,
) -> None:
    project = documentation_project(work)
    child = project / "a"
    root = docs_keys(docs_run(work, project=project))
    nested = docs_keys(docs_run(work, project=child))
    assert all(root.values())
    assert all(nested.values())
    assert FrozenOrderedSet.of(root.values()).isdisjoint(nested.values())

    write(child / "README.md", text="# Changed\n")
    with_heading = docs_run(work, project=project)
    assert with_heading.status == 1
    changed = docs_keys(with_heading)
    assert changed.get("doc-links") != root.get("doc-links")
    assert changed.get("glossary") == root.get("glossary")
    assert changed.get("markdown") == root.get("markdown")

    _ = (child / "README.md").rename(child / "CLAUDE.md")
    moved = docs_keys(docs_run(work, project=project))
    assert moved.get("doc-links") != changed.get("doc-links")
    assert moved.get("glossary") == root.get("glossary")
    assert moved.get("markdown") == root.get("markdown")


def test_glossary_keys_follow_governed_svg_and_ancestor_glossary(
    work: Path,
) -> None:
    project = documentation_project(work)
    child = project / "a"
    root = docs_keys(docs_run(work, project=project))
    nested = docs_keys(docs_run(work, project=child))

    write(
        child / "drawing.svg",
        text=web_fixture(
            "test_runner/glossary-keys-follow-governed-svg-and-ancestor-glossary.html"
        ),
    )
    with_svg = docs_keys(docs_run(work, project=child))
    assert with_svg.get("glossary") != nested.get("glossary")
    assert with_svg.get("doc-links") == nested.get("doc-links")
    assert with_svg.get("markdown") == nested.get("markdown")
    assert docs_keys(docs_run(work, project=project)) == root

    write(
        child / "drawing.svg",
        text=web_fixture(
            "test_runner/glossary-keys-follow-governed-svg-and-ancestor-glossary-3.html"
        ),
    )
    edited = docs_keys(docs_run(work, project=child))
    assert edited.get("glossary") != with_svg.get("glossary")

    write(
        project / "GLOSSARY.md",
        text="**Check**: A named step.\n_Avoid_: Part\n",
    )
    assert docs_keys(docs_run(work, project=child)).get(
        "glossary"
    ) != edited.get("glossary")


def test_documentation_keys_follow_document_membership_and_specs(
    work: Path,
) -> None:
    project = documentation_project(work)
    before = docs_keys(docs_run(work, project=project))
    document = project / "PRINCIPLES.md"
    write(document, text="Another document.\n")
    added = docs_keys(docs_run(work, project=project))
    assert all(added.get(name) != before.get(name) for name in before)
    document.unlink()
    assert docs_keys(docs_run(work, project=project)) == before

    manifest = project / "checks.toml"
    write(manifest, text='specs = "docs"\n' + read(manifest))
    configured = docs_keys(docs_run(work, project=project))
    assert configured.get("markdown") != before.get("markdown")
    assert configured.get("doc-links") == before.get("doc-links")
    assert configured.get("glossary") == before.get("glossary")


def test_documentation_keys_retain_check_implementation_reads(
    work: Path,
) -> None:
    project = work / "project"
    checker = project / "app.py"
    write(checker, text="def judge() -> int:\n    return 1\n")
    write(project / "README.md", text="# Example\n")
    links = partial(
        documented_check,
        name="doc-links",
        checkers=(Checker(module=module_name("app"), qualname="judge"),),
    )
    fake = FakeLanguage(declared=FrozenList(), made=FrozenList(links))
    [before] = run_fake(work, fake=fake).of("doc-links")
    assert before.key
    write(checker, text="def judge() -> int:\n    return 2\n")
    [after] = run_fake(work, fake=fake).of("doc-links")
    assert after.key
    assert after.key != before.key


def test_doc_links_key_distinguishes_different_kinds_of_path_targets(
    work: Path,
) -> None:
    project = work / "project"
    write(project / "README.md", text="See [code](a/tool.py) in `tool.py`.\n")
    target = project / "a/tool.py"
    write(target, text="VERSION = 1\n")
    before = docs_run(work, project=project)
    assert before.status == 0

    target.unlink()
    write(target / "inside", text="The link can still resolve to the folder.\n")
    after = docs_run(work, project=project)
    assert after.status == 1
    assert docs_keys(after).get("doc-links") != docs_keys(before).get(
        "doc-links"
    )


def mode_log(found: Told) -> str:
    [result] = found.of("mode")
    assert result.logged is not None
    return read(Path(result.logged.log))


def staged_script(project: Path) -> Path:
    script = project / "launch now"
    write(script, text="#!/usr/bin/env python3\n")
    script.chmod(0o755)
    write(
        project / "example.txt",
        text="A shell script begins with\n#!/bin/sh\n",
    )
    track(script)
    unstaged(project / "untracked", text="#!/usr/bin/env python3\n")
    return script


def test_a_script_mode_change_invalidates_the_mode_pass(work: Path) -> None:
    project = work / "project"
    script = staged_script(project)
    verify = Selection(mode="verify")
    assert FrozenList.of(mode_run(work, project).statuses()) == (
        ("mode", ".", "passed"),
    )
    assert mode_run(work, project, verify).status == 0
    script.chmod(0o644)
    track(script)
    assert mode_run(work, project, verify).status == 1
    unstaged(script, text="Unstaged work\n")
    failed = mode_run(work, project)
    assert failed.status == 1
    assert "git update-index --chmod=+x -- 'launch now'" in mode_log(failed)
    write(project / "exceptions.toml", text=entry("launch now", rule="mode"))
    assert mode_run(work, project).status == 0
    (project / "exceptions.toml").unlink()
    unstaged(script, text="#!/usr/bin/env python3\n")
    script.chmod(0o755)
    track(script)
    assert mode_run(work, project).status == 0


def test_an_untracked_exception_excuses_no_staged_finding(work: Path) -> None:
    project = work / "project"
    script = staged_script(project)
    script.chmod(0o644)
    track(script)
    unstaged(project / "exceptions.toml", text=entry("launch now", rule="mode"))
    failed = mode_run(work, project)
    assert failed.status == 1
    assert "git update-index --chmod=+x -- 'launch now'" in mode_log(failed)
    track(project / "exceptions.toml")
    assert mode_run(work, project).status == 0


def root_script(root: Path) -> Path:
    script = root / "tools/run"
    write(script, text="#!/usr/bin/env python3\n")
    write(root / "package/README.md", text="# Package\n")
    pygit2.Repository(root).config.set_multivar("core.filemode", "^", "true")
    script.chmod(0o755)
    track(script)
    return script


def test_a_nested_project_catches_a_mode_dropped_at_the_root(
    work: Path,
) -> None:
    root = work / "project"
    script = root_script(root)
    nested = root / "package"
    verify = Selection(mode="verify")
    assert mode_run(work, nested).status == 0
    script.chmod(0o644)
    assert mode_run(work, nested, verify).status == 1
    failed = mode_run(work, nested)
    assert failed.status == 1
    assert "chmod +x -- tools/run" in mode_log(failed)
    script.chmod(0o755)
    assert mode_run(work, nested).status == 0
    pygit2.Repository(root).config.set_multivar("core.filemode", "^", "false")
    script.chmod(0o644)
    assert mode_run(work, nested).status == 0


def whole(_: Context) -> CheckWork:
    return settled(Ok(Verdict(status=Passed())))


def scan(_: Context, *, selected: OrderedSequence[str]) -> CheckWork:
    result = Verdict(status=Passed(), passed=FrozenOrderedSet.of(selected))
    return settled(Ok(result))


def mode(context: Context) -> Check:
    found = next(
        check
        for check in repository_checks(context, policy=whole, scan=scan)
        if check.name == "mode"
    )
    return amend(found, to(Check, checkers=FrozenList()))


def test_a_nested_parts_pass_cannot_cover_the_repository_root(
    work: Path,
) -> None:
    root = work / "project"
    write(
        root / "checks.toml", text='[[part]]\nlanguage = "python"\npath = "a"\n'
    )
    fake = FakeLanguage(
        declared=FrozenList(),
        made=FrozenList(partial(documented_check, name="parts")),
    )
    given = started(work, fake=fake)
    nested = amend(given, to(Run, project=root / "a"))
    passed = reported_sync(work, begun=nested)
    assert passed.status == 0
    verified = amend(given, to(Run, selection=Selection(mode="verify")))
    missing = reported_sync(work, begun=verified)
    assert missing.status == 1
    failed = reported_sync(work, begun=given)
    assert failed.status == 1
    [result] = failed.of("parts")
    assert result.key != docs_keys(passed).get("parts")
    assert FrozenOrderedSet.of(
        str(hit.path) for hit in result.findings
    ) == FrozenOrderedSet("app.py", "b/lib.py")
    cached = reported_sync(work, begun=nested)
    assert FrozenList.of(cached.statuses()) == (("parts", ".", "recorded"),)
