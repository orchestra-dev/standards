from collections.abc import Generator, Mapping
from contextlib import chdir, contextmanager
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns
from tempfile import TemporaryDirectory
from typing import Final

import uv_build

build_editable: Final = uv_build.build_editable

PIN_FILES: Final = (
    ".python-version",
    "pyproject.toml",
    "uv.lock",
    "checks.toml",
    "packages/typescript/src/standards_typescript/config/tools/package.json",
    "packages/typescript/src/standards_typescript/config/tools/package-lock.json",
)


@contextmanager
def bundled_source() -> Generator[Path]:
    source = Path.cwd()
    pins = Path("src/checks/pins")
    if (source / pins).is_dir():
        yield source
        return
    with TemporaryDirectory(prefix="checks-build-") as temporary:
        staging = Path(temporary)
        _ = copytree(
            source / "src",
            staging / "src",
            ignore=ignore_patterns("__pycache__"),
        )
        _ = copy2(source / "pyproject.toml", staging)
        _ = copytree(
            source / "build_backend",
            staging / "build_backend",
            ignore=ignore_patterns("__pycache__"),
        )
        for name in PIN_FILES:
            target = staging / pins / name
            target.parent.mkdir(parents=True, exist_ok=True)
            _ = copy2(source.parent / name, target)
        yield staging


def build_sdist(
    sdist_directory: str,
    config_settings: Mapping[str, object] | None = None,
) -> str:
    output = str(Path(sdist_directory).resolve())
    with bundled_source() as source, chdir(source):
        return uv_build.build_sdist(output, config_settings=config_settings)


def build_wheel(
    wheel_directory: str,
    config_settings: Mapping[str, object] | None = None,
    metadata_directory: str | None = None,
) -> str:
    output = str(Path(wheel_directory).resolve())
    metadata = (
        str(Path(metadata_directory).resolve()) if metadata_directory else None
    )
    with bundled_source() as source, chdir(source):
        return uv_build.build_wheel(
            output, config_settings=config_settings, metadata_directory=metadata
        )
