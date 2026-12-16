from functools import partial
from os.path import relpath
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.languages.judging import texts
from checks.plan.units import At, Config, item_path, setting_path
from checks.runtime.git import shown
from checks.runtime.process import invoked
from checks.runtime.units import repo_path
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok, Result, collected, raised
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


def member_manifests(
    context: Context,
) -> Result[FrozenOrderedDict[Path, Pyproject], Malformed]:
    found = invoked(context, argv=("uv", "workspace", "list", "--paths"))
    listed = found.stdout.decode().splitlines() if found.status == 0 else ()
    top = run(canonical(Path(workspace(context))), core_limit=1).value
    shared = pyproject_loaded(top.as_posix())
    if isinstance(shared, Err):
        return Err(shared.error)
    loaded = collected(
        Ok((
            place,
            inherited(
                declared.value,
                root=shared.value,
                folder=PurePosixPath(relpath(top, place)),
            ),
        ))
        if isinstance(declared := pyproject_loaded(path), Ok)
        else Err(declared.error)
        for path in listed
        if path
        for place in (run(canonical(Path(path)), core_limit=1).value,)
    )
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(FrozenOrderedDict(loaded.value))


def workspace_members(
    context: Context,
) -> Result[FrozenOrderedDict[str, str], Malformed]:
    loaded = member_manifests(context)
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(
        FrozenOrderedDict(
            (declared.name, place.as_posix())
            for place, declared in loaded.value.items()
        ),
    )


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
    if isinstance(own, Err) or top is None:
        return own
    shared = pyproject_loaded(top.as_posix())
    if isinstance(shared, Err):
        return shared
    folder = PurePosixPath(
        relpath(top, run(canonical(Path(context.project)), core_limit=1).value)
    )
    return Ok(inherited(own.value, root=shared.value, folder=folder))


def dependencies(context: Context) -> Result[FrozenList[Path], Malformed]:
    root = context.project
    own = sourced_pyproject(context)
    if isinstance(own, Err):
        return Err(own.error)
    members = (
        workspace_members(context)
        if workspace_sourced(own.value)
        else Ok(FrozenOrderedDict[str, str]())
    )
    if isinstance(members, Err):
        return Err(members.error)
    return Ok(
        FrozenList(
            Path(root, found)
            for found in dependency_roots(own.value, members=members.value)
        ),
    )


def git_pins(context: Context) -> Result[FrozenList[GitPin], Malformed]:
    own = sourced_pyproject(context)
    if isinstance(own, Err):
        return Err(own.error)
    names = git_sourced(own.value)
    if not names:
        return Ok(FrozenList[GitPin]())
    lock = lock_of(context)
    contents = raised(run(read_regular(lock), core_limit=1))
    text = source_text(contents) if contents is not None else ""

    def at_lock(error: Malformed) -> Malformed:
        return error.at(str(lock))

    pins = decode_lock(text).failing_as(at_lock)
    if isinstance(pins, Err):
        return Err(pins.error)
    found = FrozenOrderedDict((pin.name, pin) for pin in pins.value)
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
    return Ok(FrozenList(pin for pin in pins.value if pin.name in names))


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


def trusted_cores(
    context: Context,
) -> Result[FrozenList[ModuleName], Malformed]:
    found = dependencies(context)
    if isinstance(found, Err):
        return Err(found.error)
    pins = git_pins(context)
    if isinstance(pins, Err):
        return Err(pins.error)
    cache = uv_cache(context) if pins.value else ""
    local = FrozenList(
        pyproject_loaded(dependency.as_posix()) for dependency in found.value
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
        git_pyproject(pin, cache=cache, databases=databases)
        for pin in pins.value
    )
    loaded = collected(local + git)
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(
        FrozenList(
            module
            for declared in loaded.value
            for module in purity.trusted_modules(declared)
        ),
    )


def pure(
    context: Context,
    *,
    files: Iterable[str],
) -> Result[Outcome, Malformed]:
    root = context.project
    declared = pyproject_loaded(root)
    if isinstance(declared, Err):
        return Err(declared.error)
    exceptions = declared_exceptions(root)
    if isinstance(exceptions, Err):
        return Err(exceptions.error)
    trusted = trusted_cores(context)
    if isinstance(trusted, Err):
        return Err(trusted.error)
    return Ok(
        purity.run(
            declared.value,
            sources=texts(root, paths=files),
            exceptions=exceptions.value,
            trusted=trusted.value,
        ),
    )


def shared_sources(context: Context) -> Iterator[Config]:
    snapshot = context.snapshot
    top = shared_root(context)
    if isinstance(snapshot, Err) or top is None:
        return iter(())
    root = run(canonical(Path(snapshot.value.root)), core_limit=1).value
    shared = repo_path(Path(top, PYPROJECT), root=root)
    return (
        Config(file=At(path=found), under=UV_SOURCES)
        for found in (shared,)
        if found is not None
    )


def trusted_sources(context: Context) -> FrozenList[Config]:
    snapshot = context.snapshot
    own = sourced_pyproject(context)
    found = dependencies(context)
    if (
        isinstance(snapshot, Err)
        or isinstance(own, Err)
        or isinstance(found, Err)
    ):
        return FrozenList()
    root = run(canonical(Path(snapshot.value.root)), core_limit=1).value
    lock = repo_path(lock_of(context), root=root)
    return FrozenList((
        *shared_sources(context),
        *(
            Config(file=At(path=path), under=under)
            for dependency in found.value
            if (path := repo_path(Path(dependency, PYPROJECT), root=root))
            is not None
            for under in DECLARED_CORE
        ),
        *(
            Config(file=At(path=lock), under=item_path("package", item=name))
            for name in git_sourced(own.value)
            if lock is not None
        ),
    ))
