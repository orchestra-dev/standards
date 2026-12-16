from pathlib import Path, PurePosixPath

from std.collections import FrozenList, FrozenOrderedSet
from std.result import Err, Ok, Result, catching, collected
from std.schema import Malformed
lazy from librarian.shell.process_environment import EnvironmentVariables

from standards_rust.languages.payloads import decode_manifest
from standards_rust.rules.config import CargoManifest
from standards_rust.rules.manifests import (
    LAYOUT,
    MANIFEST,
    Member,
    member_patterns,
    metadata,
)
lazy from standards_rust.rules.cargo import MetadataPayload


def manifest_at(folder: Path) -> Result[CargoManifest, Malformed]:
    path = folder / MANIFEST
    match decode_manifest(path.read_text(encoding="utf-8")):
        case Err(error):
            return Err(error.at(str(path)))
        case found:
            return found


def member_at(folder: Path) -> Result[Member, Malformed]:
    manifest = manifest_at(folder)
    if isinstance(manifest, Err):
        return Err(manifest.error)
    files = (
        PurePosixPath(found.relative_to(folder).as_posix())
        for glob in LAYOUT
        for found in folder.glob(glob)
    )
    return Ok(
        Member(
            folder=folder.as_posix(),
            manifest=manifest.value,
            files=FrozenOrderedSet(sorted(files)),
        ),
    )


def members(
    root: Path,
    *,
    manifest: CargoManifest,
) -> Result[FrozenList[Member], Malformed]:
    return collected(
        member_at(path.parent)
        for pattern in member_patterns(manifest)
        for path in sorted(root.glob(f"{pattern}/{MANIFEST}"))
    )


def payload(
    root: Path,
    *,
    target: str | None,
) -> Result[MetadataPayload, Malformed]:
    manifest = manifest_at(root)
    if isinstance(manifest, Err):
        return Err(manifest.error)
    found = members(root, manifest=manifest.value)
    if isinstance(found, Err):
        return Err(found.error)
    return metadata(
        root.as_posix(),
        manifest=manifest.value,
        members=found.value,
        target=target,
    )


def described(
    project: str,
    *,
    environment: EnvironmentVariables,
) -> Result[MetadataPayload, Malformed] | None:
    root = Path(project).absolute()
    target = environment.get("CARGO_TARGET_DIR")
    match read_payload(root, target=target):
        case Ok(found):
            return Ok(found)
        case Err(Malformed() as malformed):
            return Err(malformed)
        case Err(FileNotFoundError()):
            return None
        case unreadable:
            return Err(Malformed(message=str(unreadable.error)))


@catching(OSError)
def read_payload(
    root: Path,
    *,
    target: str | None,
) -> Result[MetadataPayload, Malformed]:
    return payload(root, target=target)
