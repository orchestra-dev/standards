from dataclasses import field
from typing import Final, final

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err, Ok, Result
from std.schema import FrozenJsonValue, Malformed

from checks.base.schema import Schema
lazy from checks.base.collections import ReadableMapping

MANIFEST: Final = "package.json"


@final
@record
class PackageManifest:
    name: str | None = None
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


type Manifests = ReadableMapping[str, Result[PackageManifest, Malformed]]

PACKAGE_MANIFEST: Final[Schema[PackageManifest]] = Schema(
    name="PackageManifest",
)


def load_package_json(
    document: Result[PackageManifest, Malformed] | None,
    *,
    path: str = MANIFEST,
) -> Result[PackageManifest, Malformed]:
    match document:
        case None:
            return Ok(PackageManifest())
        case Err(error):
            return Err(error.at(path))
        case _:
            return document
