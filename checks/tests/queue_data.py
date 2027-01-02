from enum import Enum, auto
from functools import partial
from os import environ
from pathlib import Path
from typing import Final
lazy from collections.abc import Iterator

import pygit2
from pygit2.enums import ResetMode
from standards_testkit.helpers import GIT, PINS, entry, pin_files
from standards_testkit.runner import FakeLanguage, controlled, loadable
from standards_testkit.shells import PINNED, cache_at, committed, faked, shell
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.record import amend, to

from checks.base.pins import PYTHON_TOOLS
from checks.base.values import Reason, Skipped, Verdict
from checks.plan.declaration import Check, Command, Finished, Invocation
lazy from checks.plan.host import Shell

MAIN: Final = "refs/notes/librarian-outcomes-main"


PR: Final = "refs/notes/librarian-outcomes-pr/17"


PART: Final = '[[part]]\nlanguage = "python"\npath = "."\n'


PARTS: Final = PART + 'test-env = ["FIXTURE"]\n'


SKIPPED: Final = Check(
    name="test",
    run=Verdict(status=Skipped(reason=Reason(text="fixture"))),
    checkers=FrozenList(),
)


KNOWN: Final = FrozenOrderedDict.of({
    "python": partial(loadable, FakeLanguage(declared=FrozenList(SKIPPED))),
})


def verify_at(project: Path, *, scope: str, fixture: str = "initial") -> Shell:
    if not (project / ".venv").exists():
        metadata = FrozenOrderedDict.of_pairs(tool_metadata())
        write(project, files=metadata)
    environment = GIT | cache_at(project.parent / f"{project.name}-cache")
    return amend(
        shell(
            project,
            known=KNOWN,
            environment=environment
            | FrozenOrderedDict.of({
                "FIXTURE": fixture,
                "LIBRARIAN_OUTCOME_SCOPE": scope,
            }),
        ),
        to(
            Shell,
            home=project,
        ),
    )


def counted_row(count: int) -> str:
    return entry("subject", rule="tidy") + f"count = {count}\n"


def distribution_versions() -> Iterator[tuple[str, str]]:
    return (
        (name, version)
        for tool, version in PINS.versions().items()
        if (name := PYTHON_TOOLS.get(tool)) is not None
    )


def tool_metadata() -> Iterator[tuple[str, str]]:
    for name, version in distribution_versions():
        info = f"{name}-{version}.dist-info"
        folder = f".venv/lib/python3/site-packages/{info}"
        yield f"{folder}/METADATA", f"Name: {name}\nVersion: {version}\n"
        yield f"{folder}/RECORD", f"{info}/METADATA,,\n{info}/RECORD,,\n"


def tool_lock() -> str:
    return 'version = 1\nrequires-python = ">=3.15"\n' + "".join(
        f'\n[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {{ registry = "https://pypi.org/simple" }}\n'
        for name, version in distribution_versions()
    )


def fixture_files(parts: str) -> OrderedMapping[str, str]:
    pins = pin_files()
    _, heading, policy = pins.get("checks.toml", "").partition("\n[tools]\n")
    return FrozenOrderedDict.of({
        **pins,
        ".gitignore": ".venv\n",
        "fixture.py": "VALUE = 1\n",
        "checks.toml": parts + heading + policy,
        "exceptions.toml": counted_row(2),
        "pyproject.toml": f'[tool.uv]\nrequired-version = "=={PINS.UV}"\n',
        "uv.lock": tool_lock(),
    })


class QueueCase(Enum):
    MATCHED = auto()
    RAISED_COUNTS = auto()
    UNPROVEN = auto()


def queue_event(shell_at: Shell) -> Shell:
    return amend(
        shell_at,
        to(
            Shell,
            environment=shell_at.environment
            | FrozenOrderedDict.of({"GITHUB_EVENT_NAME": "merge_group"}),
        ),
    )


def delta_fixture(
    project: Path,
    *,
    status: int,
    scope: str = "",
    quick_status: int = 0,
) -> Shell:
    supplied = verify_at(project, scope=scope)
    calls = project.parent / "calls"

    def invoke(invocation: Invocation) -> Finished:
        match invocation.argv:
            case [("quick" | "test" | "cases") as name]:
                assert "GH_TOKEN" not in invocation.env
                assert "GITHUB_TOKEN" not in invocation.env
                with calls.open("a", encoding="utf-8") as log:
                    _ = log.write(f"{name}\n")
                changed = invocation.env.get("FIXTURE") == "changed"
                if changed:
                    assert "GITHUB_TOKEN" not in environ
                if name == "quick":
                    return Finished(status=quick_status)
                return Finished(status=status if changed else 0)
            case _:
                return PINNED(invocation)

    checks = FrozenList.of(
        Check(
            name=name,
            run=Command(argv=FrozenList(name)),
            checkers=FrozenList(),
        )
        for name in ("quick", "test")
    )
    return amend(
        supplied,
        to(
            Shell,
            tools=faked(invoke),
            profile=controlled("checks.toml"),
            languages=FrozenOrderedDict.of({
                "python": partial(loadable, FakeLanguage(declared=checks)),
            }),
        ),
    )


QUEUE: Final = "refs/heads/queue"
SIGNER: Final = pygit2.Signature("fixture", "fixture@localhost")


def origin_for(project: Path) -> pygit2.Repository:
    return pygit2.Repository(project.parent / "origin.git")


def remote_refs(project: Path) -> OrderedMapping[str, str]:
    repo = origin_for(project)
    return FrozenOrderedDict.of_pairs(
        (ref, str(repo.lookup_reference(ref).target))
        for ref in sorted(repo.references)
    )


def checkout(folder: Path, *, branch: str) -> None:
    repo = pygit2.init_repository(folder, initial_head=branch)
    source = repo.remotes.create("origin", str(folder.parent / "origin.git"))
    _ = source.fetch()
    repo.reset(repo.revparse_single(f"origin/{branch}").id, ResetMode.HARD)


def revision(folder: Path, name: str = "HEAD") -> str:
    return str(pygit2.Repository(folder).revparse_single(name).id)


def topic(tmp_path: Path, *, parts: str) -> Path:
    project = tmp_path / "project"
    base = committed(project, files=fixture_files(parts))
    head = committed(project, files=FrozenOrderedDict.of({"subject": "data"}))
    origin = tmp_path / "origin.git"
    bare = pygit2.init_repository(origin, bare=True)
    _ = pygit2.Repository(project).remotes.create("origin", str(origin))
    source = bare.remotes.create("source", str(project))
    _ = source.fetch()
    _ = bare.references.create(MAIN, base)
    _ = bare.references.create(PR, head)
    return project


def grouped(project: Path, *, scenario: QueueCase) -> tuple[Path, str]:
    repo = pygit2.Repository(project)
    head = repo.head.peel(pygit2.Commit)
    repo.reset(repo.revparse_single("HEAD^").id, ResetMode.HARD)
    if scenario is QueueCase.RAISED_COUNTS:
        _ = committed(
            project,
            files=FrozenOrderedDict.of({"exceptions.toml": counted_row(1)}),
        )
    queue = repo.create_commit(
        QUEUE,
        SIGNER,
        SIGNER,
        "queue fixture",
        head.tree_id,
        [repo.head.target, head.id],
    )
    bare = origin_for(project)
    source = next(remote for remote in bare.remotes if remote.name == "source")
    _ = source.fetch()
    _ = bare.references.create(QUEUE, queue)
    fresh = project.parent / "fresh"
    checkout(fresh, branch="queue")
    return fresh, str(head.id)


def landed(project: Path) -> None:
    bare = origin_for(project)
    bare.references.delete(PR)
    _ = bare.references.create("refs/heads/main", revision(project))
