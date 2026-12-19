from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from librarian.core.dependencies import Git
from librarian.shell.manifests import read_lock
from std.codec import decode_text, toml
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.files import read_bytes
from std.result import Ok, catching
from std.runtime import run

from checks.runtime.keying import Input, input_digest


def installed_revisions(root: Path) -> OrderedMapping[str, str]:
    match run(
        read_bytes(root / "uv.lock") >> decode_text >> toml.decode, core_limit=1
    ):
        case Ok(lock):
            return FrozenOrderedDict(
                (str(package.name), source.commit)
                for package in read_lock(lock)
                if isinstance(source := package.source, Git) and source.commit
            )
        case _:
            return FrozenOrderedDict()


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
    return input_digest(FrozenList(shipped))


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


def installed_identity(root: Path, *, language: str) -> str:
    revisions = installed_revisions(root)
    names = ("checks", f"standards-{language}")
    return ",".join(
        f"{name}@{identity}"
        for name in names
        if (identity := distribution_identity(name, revisions=revisions))
        is not None
    )
