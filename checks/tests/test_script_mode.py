from pathlib import PurePosixPath
lazy from collections.abc import Iterator

from standards_testkit.helpers import entry, load
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)

from checks.base.git_index import File
from checks.base.values import Finding, Outcome
from checks.rules.repository.script_mode import Modes, checked


def shells(shebangs: OrderedMapping[PurePosixPath, str]) -> Iterator[str]:
    files = FrozenList(File(path=path, blob="100755 0") for path in shebangs)
    modes = Modes(
        index=files,
        scripts=FrozenOrderedSet(shebangs),
        worktree=files,
        worktree_scripts=FrozenOrderedSet(shebangs),
        shebangs=FrozenOrderedDict(shebangs.items()),
    )
    *found, _ = checked(modes, exceptions=load(None)).lines
    return (path for path, _, _ in (line.partition(":") for line in found))


def test_a_shell_script_is_named_by_the_first_word_its_shebang_runs() -> None:
    found = shells(
        FrozenOrderedDict.of({
            PurePosixPath("spaced"): "#! /bin/sh",
            PurePosixPath("env"): "#!/usr/bin/env -S bash -eu",
            PurePosixPath("python"): "#!/usr/bin/env python3 sh",
            PurePosixPath("bare"): "#!",
        }),
    )
    assert FrozenList(found) == ("spaced", "env")


def test_a_mode_exception_for_an_executable_script_is_stale() -> None:
    files = FrozenList((File(path=PurePosixPath("run"), blob="100755 0"),))
    modes = Modes(
        index=files,
        scripts=FrozenOrderedSet((PurePosixPath("run"),)),
        worktree=files,
        worktree_scripts=FrozenOrderedSet((PurePosixPath("run"),)),
        shebangs=FrozenOrderedDict.of({
            PurePosixPath("run"): "#!/usr/bin/python3"
        }),
    )
    exceptions = load(entry("run", rule="mode"))
    found = checked(modes, exceptions=exceptions)
    assert found.lines == (
        "exceptions.toml (run, mode): matches no finding; fix: remove the entry",
        "Found 1 issues",
    )


def test_a_script_without_its_bit_and_a_shell_script_are_findings() -> None:
    modes = Modes(
        index=FrozenList((
            File(path=PurePosixPath("run"), blob="100644 0"),
            File(path=PurePosixPath("build.sh"), blob="100644 1"),
        )),
        scripts=FrozenOrderedSet((PurePosixPath("run"),)),
        worktree=FrozenList((
            File(path=PurePosixPath("run"), blob="100755 0"),
        )),
        worktree_scripts=FrozenOrderedSet((PurePosixPath("run"),)),
        shebangs=FrozenOrderedDict.of({
            PurePosixPath("run"): "#!/usr/bin/python3"
        }),
    )
    found = checked(modes, exceptions=load(None))
    unset = (
        "starts with `#!/` but is not executable; fix: run"
        " `git update-index --chmod=+x -- run` from the repository root"
    )
    shell = (
        "is a shell script; fix: rewrite it in Python, or, if it can't apply,"
        " a `shell-script` exception with its reason"
    )
    assert found == Outcome(
        lines=FrozenList((
            f"run: {unset}",
            f"build.sh: {shell}",
            "Found 2 issues",
        )),
        status=1,
        findings=FrozenList((
            Finding(rule="mode", message=unset, path=PurePosixPath("run")),
            Finding(
                rule="shell-script",
                message=shell,
                path=PurePosixPath("build.sh"),
            ),
        )),
    )
    excepted = load(
        entry("run", rule="mode") + entry("build.sh", rule="shell-script"),
    )
    assert checked(modes, exceptions=excepted) == Outcome(
        lines=FrozenList(("All checks passed",)),
    )


def yaml_modes(*paths: PurePosixPath) -> Modes:
    files = FrozenList(File(path=path, blob="100644 0") for path in paths)
    return Modes(
        index=files,
        scripts=FrozenOrderedSet(),
        worktree=files,
        worktree_scripts=FrozenOrderedSet(),
        shebangs=FrozenOrderedDict(),
    )


def test_yaml_outside_the_places_only_yaml_is_read_is_a_finding() -> None:
    modes = yaml_modes(
        PurePosixPath(".github/workflows/checks.yml"),
        PurePosixPath("action.yaml"),
        PurePosixPath("lint/sgconfig.yml"),
        PurePosixPath("lint/rules/rule.yml"),
        PurePosixPath("compose.yaml"),
    )
    yaml = (
        "is YAML; fix: rewrite it as TOML, or, if its tool reads only YAML, a"
        " `yaml-config` exception with its reason"
    )
    assert checked(modes, exceptions=load(None)) == Outcome(
        lines=FrozenList((f"compose.yaml: {yaml}", "Found 1 issues")),
        status=1,
        findings=FrozenList((
            Finding(
                rule="yaml-config",
                message=yaml,
                path=PurePosixPath("compose.yaml"),
            ),
        )),
    )
    excepted = load(entry("compose.yaml", rule="yaml-config"))
    assert checked(modes, exceptions=excepted) == Outcome(
        lines=FrozenList(("All checks passed",)),
    )
    stale = (
        "exceptions.toml (compose.yaml, yaml-config): matches no finding;"
        " fix: remove the entry"
    )
    assert checked(yaml_modes(), exceptions=excepted).lines == (
        stale,
        "Found 1 issues",
    )


def test_only_the_github_issue_template_folder_allows_template_yaml() -> None:
    modes = yaml_modes(
        PurePosixPath(".github/ISSUE_TEMPLATE/bug.yml"),
        PurePosixPath(".github/ISSUE_TEMPLATE/config.yaml"),
        PurePosixPath(".github/ISSUE_TEMPLATE/nested/bug.yml"),
        PurePosixPath(".github/ISSUE_TEMPLATES/bug.yml"),
    )
    outcome = checked(modes, exceptions=load(None))
    assert FrozenList(str(finding.path) for finding in outcome.findings) == (
        ".github/ISSUE_TEMPLATE/nested/bug.yml",
        ".github/ISSUE_TEMPLATES/bug.yml",
    )
