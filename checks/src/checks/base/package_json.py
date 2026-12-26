from dataclasses import field
from pathlib import PurePosixPath
from typing import Final, final

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from std.collections import OrderedMapping

from checks.base.schema import FrozenJsonValue, Schema

MANIFEST: Final = "package.json"
MANIFEST_PATH: Final = PurePosixPath(MANIFEST)


@final
@record
class PackageManifest:
    name: str | None = None
    version: str | None = None
    layer: FrozenJsonValue = None
    workspaces: FrozenList[str] = field(default_factory=FrozenList)
    imports: FrozenOrderedDict[str, FrozenJsonValue] = field(
        default_factory=FrozenOrderedDict,
    )
    dependencies: FrozenOrderedDict[str, FrozenJsonValue] = field(
        default_factory=FrozenOrderedDict,
    )
    dev_dependencies: FrozenOrderedDict[str, FrozenJsonValue] = field(
        default_factory=FrozenOrderedDict,
    )


type Manifests = OrderedMapping[
    PurePosixPath, Result[PackageManifest, Malformed]
]

PACKAGE_MANIFEST: Final[Schema[PackageManifest]] = Schema(
    name="PackageManifest",
)


def load_package_json(
    document: Result[PackageManifest, Malformed] | None,
    *,
    path: PurePosixPath = MANIFEST_PATH,
) -> Result[PackageManifest, Malformed]:
    match document:
        case None:
            return Ok(PackageManifest())
        case Err(error):
            origin = path.as_posix()
            return Err(error.at(origin))
        case _:
            return document
