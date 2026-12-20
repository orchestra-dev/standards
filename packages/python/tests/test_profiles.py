from pathlib import Path, PurePosixPath

import pytest
from std.collections import FrozenOrderedDict

from standards_python.languages import profiles


def test_the_installed_profile_is_required_and_part_settings_are_optional(
    tmp_path: Path,
) -> None:
    assert (
        profiles.core_settings(tmp_path, part=PurePosixPath("missing")) is None
    )
    with pytest.raises(FileNotFoundError):
        _ = profiles.teaching(
            tmp_path,
            configs=(),
            core_configs=(),
            profile="missing.toml",
            guided=FrozenOrderedDict(),
        )
