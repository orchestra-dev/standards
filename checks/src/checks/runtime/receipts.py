from pathlib import Path
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

import std.files
from librarian.core.digests import content_digest
from librarian.core.keys import Invocation
from pygit2 import GitError
from std import runtime
from std.codec import Json
from std.collections import FrozenList
from std.record import record
from std.result import Ok, catching, raised, value
lazy from std.collections import OrderedMapping, OrderedSequence, OrderedSet

from checks.runtime.git import repository, resolved, top, worktree
from checks.runtime.keying import Input, input_digest
lazy from checks.plan.selection import Stage
lazy from checks.plan.units import Keyed
lazy from checks.runtime.shell import Shell

EXECUTIONS: Final = Json(FrozenList[str])
CURRENT: Final = "standards-run"
RECEIPT: Final = "standards-receipt.json"
IMPORTED: Final = "STANDARDS_VERIFIED_RECEIPT"


@final
@record
class Checkout:
    commit: str
    tree: str
    index: str


@final
@record
class Receipt:
    run: str
    checkout: Checkout
    executions: FrozenList[str]


@final
@record
class Started:
    folder: Path
    run: str
    checkout: Checkout


def facts(each: Keyed) -> Iterator[Input]:
    for unit in each.units:
        check = unit.check
        yield Input("tool", check.tool.name, check.tool.version)
        yield Input("scope", each.scope, each.fingerprints.get(unit, ""))
        match check.invocation:
            case Invocation(arguments=arguments):
                yield from (
                    Input("argument", "", argument) for argument in arguments
                )
            case _:
                pass


def needed[S: OrderedSequence[Keyed]](
    part: str,
    *,
    units: OrderedMapping[str, S],
    completed: OrderedSet[tuple[str, str]] | None = None,
) -> Iterator[str]:
    for name, scopes in units.items():
        fresh = FrozenList(each for each in scopes if not each.keys)
        if fresh and (
            completed is None
            or all((name, each.scope) in completed for each in fresh)
        ):
            yield input_digest(
                FrozenList((
                    Input("check", part, name),
                    *(fact for each in fresh for fact in facts(each)),
                ))
            )


def rendered(proof: Receipt) -> str:
    return raised(Json(Receipt).render(proof))


def saved(path: Path, *, text: str) -> None:
    raised(
        runtime.run(
            text >> std.files.write(str, mode="replace") >> path, core_limit=1
        )
    )


def read(path: Path) -> str:
    match runtime.run(path >> std.files.read(str), core_limit=1):
        case Ok(text):
            return text
        case _:
            return ""


def journal(folder: Path, *, project: Path, stage: Stage) -> Path:
    return (
        folder
        / f"executed-{content_digest(project.as_posix().encode())}-{stage}.json"
    )


def recorded(
    folder: Path,
    *,
    project: Path,
    stage: Stage,
    executions: Iterable[str],
) -> None:
    path = journal(folder, project=project, stage=stage)
    write_executions(path, executions=executions, mode="exclusive")


def write_executions(
    path: Path,
    *,
    executions: Iterable[str],
    mode: std.files.WriteMode,
) -> None:
    stamps = FrozenList(executions)
    publish = Ok(stamps) >> std.files.write(EXECUTIONS, mode=mode) >> path
    raised(runtime.run(publish, core_limit=1))


def collected(
    folder: Path,
    *,
    projects: Iterable[Path],
    stages: OrderedSequence[Stage],
) -> FrozenList[str]:
    groups = FrozenList(
        read(journal(folder, project=project, stage=stage))
        for project in projects
        for stage in stages
    )
    return FrozenList(
        sorted(
            stamp for text in groups for stamp in raised(EXECUTIONS.parse(text))
        )
    )


def storage(folder: Path) -> Path | None:
    match repository(folder):
        case Ok(repo) if not repo.is_bare and top(repo) == folder:
            return Path(repo.path)
        case _:
            return None


@catching(OSError, ValueError, GitError)
def checkout(folder: Path) -> Checkout | None:
    match repository(folder), resolved(folder, revision="HEAD"):
        case Ok(repo), str() as commit:
            index = str(repo.index.write_tree())
        case _:
            return None
    match worktree(folder):
        case Ok(snapshot):
            return Checkout(commit=commit, tree=snapshot.tree, index=index)
        case _:
            return None


def current(folder: Path) -> Checkout | None:
    return value(checkout(folder) | Ok(None))


def started(shell: Shell) -> Started | None:
    match storage(shell.folder), shell.root:
        case Path() as folder, root if root is not None:
            name = root.folder.name
            saved(folder / CURRENT, text=name)
        case _:
            return None
    match current(shell.folder):
        case Checkout() as before:
            return Started(folder=folder, run=name, checkout=before)
        case _:
            return None


def finished(
    before: Started,
    *,
    shell: Shell,
    projects: Iterable[Path],
    stages: OrderedSequence[Stage],
) -> int:
    if shell.root is None or read(before.folder / CURRENT) != before.run:
        _ = shell.tell(
            "checks run: superseded by another run in this checkout\n"
        )
        return 2
    if before.checkout != current(shell.folder):
        _ = shell.tell(
            "checks run: checkout changed during execution, run checks again\n"
        )
        return 2
    executions = collected(shell.root.temp, projects=projects, stages=stages)
    proof = Receipt(
        run=before.run, checkout=before.checkout, executions=executions
    )
    saved(before.folder / RECEIPT, text=rendered(proof))
    return 0


def local(shell: Shell) -> Receipt | None:
    folder = storage(shell.folder)
    if folder is None:
        return None
    match Json(Receipt).parse(read(folder / RECEIPT)):
        case Ok(proof) if proof.run and proof.run == read(folder / CURRENT):
            return proof
        case _:
            return None


def supplied(shell: Shell) -> Receipt | None:
    env = shell.environment
    if env.get("GITHUB_EVENT_NAME") == "merge_group":
        return None
    if IMPORTED not in env:
        return local(shell)
    folder = storage(shell.folder)
    if (
        folder is None
        or (folder / CURRENT).exists()
        or env.get("GITHUB_EVENT_NAME") != "push"
        or env.get("GITHUB_REF") != "refs/heads/main"
    ):
        return None
    match Json(Receipt).parse(env.get(IMPORTED, "")):
        case Ok(proof) if (
            proof.checkout.commit == env.get("GITHUB_SHA") and proof.run
        ):
            return proof
        case _:
            return None


def accepted(shell: Shell) -> Receipt | None:
    proof = supplied(shell)
    if proof is None or proof.checkout != current(shell.folder):
        return None
    return proof
