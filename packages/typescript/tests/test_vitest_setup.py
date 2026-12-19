from pathlib import PurePosixPath
from typing import Final

import pytest
from std.collections import FrozenList, FrozenOrderedSet

from standards_typescript.rules.vitest_setup import declared
from tests.web_fixtures import web_fixture

CONFIG: Final = PurePosixPath("vitest.config.ts")


@pytest.mark.parametrize(
    "source",
    FrozenList((
        web_fixture("test_vitest_setup/direct-path.ts"),
        web_fixture("test_vitest_setup/quoted-key.ts"),
        web_fixture("test_vitest_setup/define-config-callback.ts"),
        web_fixture("test_vitest_setup/project-relative.ts"),
        web_fixture("test_vitest_setup/projects-root.ts"),
        web_fixture("test_vitest_setup/top-level-root.ts"),
        web_fixture("test_vitest_setup/url-object.ts"),
        web_fixture("test_vitest_setup/mapped-parenthesized.ts"),
        web_fixture("test_vitest_setup/mapped-arrow.ts"),
    )),
)
def test_configured_paths_identify_the_setup_file(source: str) -> None:
    assert declared(CONFIG, text=source) == FrozenOrderedSet((
        PurePosixPath("tests/recording.ts"),
    ))


@pytest.mark.parametrize(
    "source",
    FrozenList((
        web_fixture("test_vitest_setup/decoy.ts"),
        web_fixture("test_vitest_setup/misplaced.ts"),
        web_fixture("test_vitest_setup/environment.ts"),
        web_fixture("test_vitest_setup/glob.ts"),
        web_fixture("test_vitest_setup/outside-root.ts"),
        web_fixture("test_vitest_setup/dynamic-root.ts"),
        web_fixture("test_vitest_setup/spread.ts"),
        web_fixture("test_vitest_setup/referenced-config.ts"),
        web_fixture("test_vitest_setup/conditional-return.ts"),
        web_fixture("test_vitest_setup/foreign-factory.ts"),
        web_fixture("test_vitest_setup/mapped-other-url.ts"),
        web_fixture("test_vitest_setup/dynamic-list.ts"),
        web_fixture("test_vitest_setup/async-map.ts"),
        web_fixture("test_vitest_setup/mutation-in-map.ts"),
    )),
)
def test_ambiguous_configuration_grants_no_setup_role(source: str) -> None:
    assert declared(CONFIG, text=source) == FrozenOrderedSet()
