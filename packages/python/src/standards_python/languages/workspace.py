from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final, Never
lazy from collections.abc import Iterable, Iterator

from checks.languages.judging import readable, readable_texts
from checks.plan.units import At, Config, item_path, setting_path
from checks.runtime.git import shown
from checks.runtime.process import invoked
from checks.runtime.units import repo_path
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)
from std.effect import Effect, Steps, collected, do
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from checks.base.modules import ModuleName
lazy from checks.base.values import Outcome
lazy from checks.plan.declaration import Context

from standards_python.languages.files import (
    canonical,
    regular,
    sorted_paths,
)
from standards_python.languages.payloads import decode_lock, decode_pyproject
from standards_python.languages.sourced import (
    PYPROJECT,
    declared_exceptions,
    pyproject_loaded,
)
from standards_python.rules import purity
from standards_python.rules.dependencies import (
    dependency_roots,
    git_manifest,
    git_sourced,
    inherited,
    workspace_sourced,
)
from standards_python.rules.pyproject import GitPin, Pyproject, load_pyproject

LOCK: Final = "uv.lock"
GIT_DATABASES: Final = "git-v*/db/*"
DECLARED_CORE: Final = (
    setting_path("tool", "importlinter"),
    setting_path("tool", "standards", "pure"),
)
UV_SOURCES: Final = setting_path("tool", "uv", "sources")


@do
def workspace(context: Context) -> Steps[Path, Never]:
    found = yield from invoked(context, argv=("uv", "workspace", "dir"))
    root = found.stdout.decode().strip()
    return Path(root) if found.status == 0 and root else context.project


@do
def lock_of(context: Context) -> Steps[Path, Never]:
    own = context.project / LOCK
    if (yield from regular(own)):
        return own
    top = yield from workspace(context)
    return top / LOCK


@do
def member_manifests(
    context: Context,
) -> Steps[FrozenOrderedDict[Path, Pyproject], Malformed]:
    found = yield from invoked(
        context, argv=("uv", "workspace", "list", "--paths")
    )
    listed = found.stdout.decode().splitlines() if found.status == 0 else ()
    folder = yield from workspace(context)
    top = yield from canonical(folder)
    shared = yield from blocking.call(partial(pyproject_loaded, top))

    @do
    def inherited_member(
        path: Path,
    ) -> Steps[tuple[Path, Pyproject], Malformed]:
        place = yield from canonical(path)
        declared = yield from blocking.call(partial(pyproject_loaded, path))
        relative = PurePosixPath(top.relative_to(place, walk_up=True))
        return place, inherited(
            declared,
            root=shared,
            folder=relative,
        )

    loaded = yield from collected(
        inherited_member(Path(line)) for line in listed if line
    )
    return FrozenOrderedDict(loaded)


def workspace_members(
    context: Context,
) -> Effect[FrozenOrderedDict[str, PurePosixPath], Malformed]:
    def named(
        loaded: OrderedMapping[Path, Pyproject],
    ) -> Iterator[tuple[str, PurePosixPath]]:
        return (
            (declared.name, PurePosixPath(place))
            for place, declared in loaded.items()
        )

    return (
        member_manifests(context)
        >> named
        >> FrozenOrderedDict[str, PurePosixPath]
    )


@do
def shared_root(context: Context) -> Steps[Path | None, Never]:
    folder = yield from workspace(context)
    top = yield from canonical(folder)
    project = yield from canonical(context.project)
    return None if top == project else top


@do
def sourced_pyproject(context: Context) -> Steps[Pyproject, Malformed]:
    own = yield from blocking.call(partial(pyproject_loaded, context.project))
    top = yield from shared_root(context)
    if top is None:
        return own
    shared = yield from blocking.call(partial(pyproject_loaded, top))
    project = yield from canonical(context.project)
    folder = top.relative_to(project, walk_up=True)
    return inherited(own, root=shared, folder=PurePosixPath(folder))


@do
def dependencies(
    context: Context,
    *,
    own: Pyproject,
) -> Steps[FrozenList[Path], Malformed]:
    members = (
        (yield from workspace_members(context))
        if workspace_sourced(own)
        else FrozenOrderedDict[str, PurePosixPath]()
    )
    return FrozenList(
        context.project / found
        for found in dependency_roots(own, members=members)
    )


@do
def git_pins(
    context: Context,
    *,
    own: Pyproject,
) -> Steps[FrozenList[GitPin], Malformed]:
    names = git_sourced(own)
    if not names:
        return FrozenList()
    lock = yield from lock_of(context)
    filename = Path(lock.name)
    text = yield from blocking.call(
        partial(readable, lock.parent, path=filename)
    )

    def at_lock(error: Malformed) -> Malformed:
        return error.at(str(lock))

    pins = yield from decode_lock(text or "").failing_as(at_lock)
    found = FrozenOrderedDict((pin.name, pin) for pin in pins)
    for name in names:
        if name not in found:
            yield from Err(
                Malformed(
                    message=(
                        f"git dependency `{name}` has no commit in {lock};"
                        " fix: run `uv lock`"
                    )
                )
            )
    return FrozenList(pin for pin in pins if pin.name in names)


@do
def uv_cache(context: Context) -> Steps[str, Never]:
    found = yield from invoked(context, argv=("uv", "cache", "dir"))
    return found.stdout.decode().strip() if found.status == 0 else ""


def git_pyproject(
    pin: GitPin,
    *,
    cache: str,
    databases: Iterable[Path],
) -> Result[Pyproject, Malformed]:
    path = git_manifest(pin)
    text = next(
        (
            found
            for database in databases
            if (found := shown(database, revision=pin.commit, path=path))
            is not None
        ),
        None,
    )
    if text is None:
        return Err(
            Malformed(
                message=(
                    f"git dependency `{pin.name}`: no {path} at {pin.commit}"
                    f" in uv's git cache `{cache}`; fix: run `uv sync`"
                ),
            ),
        )
    document = decode_pyproject(text.decode())
    return load_pyproject(document, path=path)


@do
def trusted_cores(
    context: Context,
) -> Steps[FrozenList[ModuleName], Malformed]:
    own = yield from sourced_pyproject(context)
    found = yield from dependencies(context, own=own)
    pins = yield from git_pins(context, own=own)
    cache = (yield from uv_cache(context)) if pins else ""
    if cache:
        directory = Path(cache)
        databases = yield from sorted_paths(
            partial(directory.glob, GIT_DATABASES)
        )
    else:
        databases = FrozenList[Path]()
    loaded = yield from collected((
        *(
            blocking.call(partial(pyproject_loaded, dependency))
            for dependency in found
        ),
        *(
            blocking.call(
                partial(git_pyproject, pin, cache=cache, databases=databases)
            )
            for pin in pins
        ),
    ))
    return FrozenList(
        module
        for declared in loaded
        for module in purity.trusted_modules(declared)
    )


@do
def pure(
    context: Context,
    *,
    files: Iterable[PurePosixPath],
) -> Steps[Outcome, Malformed]:
    root = context.project
    declared = yield from blocking.call(partial(pyproject_loaded, root))
    exceptions = yield from blocking.call(partial(declared_exceptions, context))
    trusted = yield from trusted_cores(context)
    sources = yield from blocking.call(
        partial(readable_texts, root, paths=files)
    )
    return purity.run(
        declared,
        sources=sources,
        exceptions=exceptions,
        trusted=trusted,
    )


@do
def shared_sources(context: Context) -> Steps[FrozenList[Config], Never]:
    match context.snapshot:
        case Ok(snapshot):
            pass
        case _:
            return FrozenList()
    top = yield from shared_root(context)
    if top is None:
        return FrozenList()
    root = yield from canonical(snapshot.root)
    shared = repo_path(top / PYPROJECT, root=root)
    if shared is None:
        return FrozenList()
    return FrozenList((Config(file=At(path=shared), under=UV_SOURCES),))


@do
def trusted_sources(context: Context) -> Steps[FrozenList[Config], Never]:
    match context.snapshot:
        case Ok(snapshot):
            pass
        case _:
            return FrozenList()
    match (yield from sourced_pyproject(context).merged()):
        case Malformed():
            return FrozenList()
        case declared:
            pass
    match (yield from dependencies(context, own=declared).merged()):
        case Malformed():
            return FrozenList()
        case local:
            pass
    root = yield from canonical(snapshot.root)
    locked = yield from lock_of(context)
    lock = repo_path(locked, root=root)
    shared = yield from shared_sources(context)
    return FrozenList((
        *shared,
        *(
            Config(file=At(path=path), under=under)
            for dependency in local
            if (path := repo_path(dependency / PYPROJECT, root=root))
            is not None
            for under in DECLARED_CORE
        ),
        *(
            Config(file=At(path=lock), under=item_path("package", item=name))
            for name in git_sourced(declared)
            if lock is not None
        ),
    ))
