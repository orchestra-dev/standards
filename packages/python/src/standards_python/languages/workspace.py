from functools import partial
from os.path import relpath
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.languages.judging import readable_texts
from checks.plan.units import At, Config, item_path, setting_path
from checks.runtime.git import shown
from checks.runtime.process import invoked
from checks.runtime.units import repo_path
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.result import Err, Ok, Result, Steps, collected, do, raised
from std.runtime import run
from std.schema import Malformed
lazy from checks.base.modules import ModuleName
lazy from checks.base.values import Outcome
lazy from checks.plan.declaration import Context

from standards_python.languages.files import (
    canonical,
    read_regular,
    regular,
    sorted_paths,
    source_text,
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


def workspace(context: Context) -> str:
    found = invoked(context, argv=("uv", "workspace", "dir"))
    root = found.stdout.decode().strip()
    return root if found.status == 0 and root else context.project


def lock_of(context: Context) -> Path:
    own = Path(context.project, LOCK)
    if run(regular(own), core_limit=1).value:
        return own
    return Path(workspace(context), LOCK)


@do
def member_manifests(
    context: Context,
) -> Steps[FrozenOrderedDict[Path, Pyproject], Malformed]:
    found = invoked(context, argv=("uv", "workspace", "list", "--paths"))
    listed = found.stdout.decode().splitlines() if found.status == 0 else ()
    top = run(canonical(Path(workspace(context))), core_limit=1).value
    shared = yield from pyproject_loaded(top.as_posix())

    def inherited_member(
        path: str,
    ) -> Result[tuple[Path, Pyproject], Malformed]:
        place = run(canonical(Path(path)), core_limit=1).value

        def manifest(declared: Pyproject) -> tuple[Path, Pyproject]:
            return place, inherited(
                declared,
                root=shared,
                folder=PurePosixPath(relpath(top, place)),
            )

        return pyproject_loaded(path) >> manifest

    loaded = yield from collected(
        inherited_member(path) for path in listed if path
    )
    return FrozenOrderedDict(loaded)


def workspace_members(
    context: Context,
) -> Result[FrozenOrderedDict[str, str], Malformed]:
    def named(
        loaded: OrderedMapping[Path, Pyproject],
    ) -> Iterator[tuple[str, str]]:
        return (
            (declared.name, place.as_posix())
            for place, declared in loaded.items()
        )

    return member_manifests(context) >> named >> FrozenOrderedDict[str, str]


def shared_root(context: Context) -> Path | None:
    top = run(canonical(Path(workspace(context))), core_limit=1).value
    return (
        None
        if top == run(canonical(Path(context.project)), core_limit=1).value
        else top
    )


def sourced_pyproject(context: Context) -> Result[Pyproject, Malformed]:
    own = pyproject_loaded(context.project)
    top = shared_root(context)
    if top is None:
        return own

    def merged(declared: Pyproject) -> Result[Pyproject, Malformed]:
        def resolved(shared: Pyproject) -> Pyproject:
            folder = PurePosixPath(
                relpath(
                    top,
                    run(canonical(Path(context.project)), core_limit=1).value,
                )
            )
            return inherited(declared, root=shared, folder=folder)

        return pyproject_loaded(top.as_posix()) >> resolved

    return own >> merged


@do
def dependencies(context: Context) -> Steps[FrozenList[Path], Malformed]:
    root = context.project
    own = yield from sourced_pyproject(context)
    members = (
        (yield from workspace_members(context))
        if workspace_sourced(own)
        else FrozenOrderedDict[str, str]()
    )
    return FrozenList(
        Path(root, found) for found in dependency_roots(own, members=members)
    )


def git_pins(context: Context) -> Result[FrozenList[GitPin], Malformed]:
    return sourced_pyproject(context) >> partial(git_pins_of, context=context)


def git_pins_of(
    own: Pyproject, *, context: Context
) -> Result[FrozenList[GitPin], Malformed]:
    names = git_sourced(own)
    if not names:
        return Ok(FrozenList[GitPin]())
    lock = lock_of(context)
    contents = raised(run(read_regular(lock), core_limit=1))
    text = source_text(contents) if contents is not None else ""

    def at_lock(error: Malformed) -> Malformed:
        return error.at(str(lock))

    def selected(
        pins: OrderedSequence[GitPin],
    ) -> Result[FrozenList[GitPin], Malformed]:
        found = FrozenOrderedDict((pin.name, pin) for pin in pins)
        for name in names:
            if name not in found:
                return Err(
                    Malformed(
                        message=(
                            f"git dependency `{name}` has no commit in {lock};"
                            " fix: run `uv lock`"
                        ),
                    ),
                )
        return Ok(FrozenList(pin for pin in pins if pin.name in names))

    return decode_lock(text).failing_as(at_lock) >> selected


def uv_cache(context: Context) -> str:
    found = invoked(context, argv=("uv", "cache", "dir"))
    return found.stdout.decode().strip() if found.status == 0 else ""


def git_pyproject(
    pin: GitPin, *, cache: str, databases: Iterable[Path]
) -> Result[Pyproject, Malformed]:
    path = git_manifest(pin)
    text = next(
        (
            found
            for database in databases
            if (found := shown(str(database), revision=pin.commit, path=path))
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
    return load_pyproject(decode_pyproject(text.decode()), path=pin.name)


@do
def trusted_cores(
    context: Context,
) -> Steps[FrozenList[ModuleName], Malformed]:
    found = yield from dependencies(context)
    pins = yield from git_pins(context)
    cache = uv_cache(context) if pins else ""
    local = FrozenList(
        pyproject_loaded(dependency.as_posix()) for dependency in found
    )
    databases = (
        run(
            sorted_paths(partial(Path(cache).glob, GIT_DATABASES)),
            core_limit=1,
        ).value
        if cache
        else FrozenList()
    )
    git = FrozenList(
        git_pyproject(pin, cache=cache, databases=databases) for pin in pins
    )
    loaded = yield from collected(local + git)
    return FrozenList(
        module
        for declared in loaded
        for module in purity.trusted_modules(declared)
    )


@do
def pure(
    context: Context,
    *,
    files: Iterable[str],
) -> Steps[Outcome, Malformed]:
    root = context.project
    declared = yield from pyproject_loaded(root)
    exceptions = yield from declared_exceptions(root)
    trusted = yield from trusted_cores(context)
    sources = yield from readable_texts(root, paths=files)
    return purity.run(
        declared,
        sources=sources,
        exceptions=exceptions,
        trusted=trusted,
    )


def shared_sources(context: Context) -> Iterator[Config]:
    snapshot = context.snapshot
    top = shared_root(context)
    match snapshot, top:
        case Ok(found_snapshot), Path() as shared_top:
            pass
        case _:
            return iter(())
    root = run(canonical(Path(found_snapshot.root)), core_limit=1).value
    shared = repo_path(Path(shared_top, PYPROJECT), root=root)
    return (
        Config(file=At(path=found), under=UV_SOURCES)
        for found in (shared,)
        if found is not None
    )


def trusted_sources(context: Context) -> FrozenList[Config]:
    snapshot = context.snapshot
    own = sourced_pyproject(context)
    found = dependencies(context)
    match snapshot, own, found:
        case Ok(found_snapshot), Ok(declared), Ok(local):
            pass
        case _:
            return FrozenList()
    root = run(canonical(Path(found_snapshot.root)), core_limit=1).value
    lock = repo_path(lock_of(context), root=root)
    return FrozenList((
        *shared_sources(context),
        *(
            Config(file=At(path=path), under=under)
            for dependency in local
            if (path := repo_path(Path(dependency, PYPROJECT), root=root))
            is not None
            for under in DECLARED_CORE
        ),
        *(
            Config(file=At(path=lock), under=item_path("package", item=name))
            for name in git_sourced(declared)
            if lock is not None
        ),
    ))
