from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Never

import std.files
from librarian.core.dependencies import Git
from librarian.shell.manifests import read_lock
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.effect import Steps, do
from std.result import Ok, catching

from checks.runtime.keying import Input, input_digest


def locked_revisions(lock: bytes | None) -> OrderedMapping[str, str]:
    if lock is None:
        return FrozenOrderedDict()
    return FrozenOrderedDict.of_pairs(
        (str(package.name), source.commit)
        for package in read_lock(lock).sources
        if isinstance(source := package.source, Git) and source.commit
    )


@catching(PackageNotFoundError)
def wheel_identity(name: str) -> str:
    found = distribution(name)
    module = name.replace("-", "_")
    files = sorted(found.files or ())
    shipped = (
        Input(kind="wheel", name=path.as_posix(), value=hash_.value)
        for path in files
        if path.is_relative_to(module) and (hash_ := path.hash) is not None
    )
    return input_digest(FrozenList.of(shipped))


def distribution_identity(
    name: str,
    *,
    revisions: OrderedMapping[str, str],
) -> str | None:
    if revision := revisions.get(name):
        return revision
    match wheel_identity(name):
        case Ok(digest):
            return digest
        case _:
            return None


@do
def installed_identity(root: Path, *, language: str) -> Steps[str, Never]:
    lock = yield from ((root / "uv.lock" >> std.files.read) | Ok(None))
    revisions = locked_revisions(lock)
    names = ("checks", f"standards-{language}")
    return ",".join(
        f"{name}@{identity}"
        for name in names
        if (identity := distribution_identity(name, revisions=revisions))
        is not None
    )
