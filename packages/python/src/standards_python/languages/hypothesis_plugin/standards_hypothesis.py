from importlib.util import find_spec
from typing import Final

import pytest
lazy from hypothesis import settings

OPTION: Final = "--standards-hypothesis-profile"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(OPTION, choices=("fast", "full", "mutation"))


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    if find_spec("hypothesis") is None:
        return

    base = settings(
        parent=settings.get_profile("default"),
        derandomize=True,
        database=None,
        deadline=200,
    )
    settings.register_profile("fast", parent=base, max_examples=50)
    settings.register_profile("full", parent=base, max_examples=1000)
    settings.register_profile(
        "mutation", parent=base, max_examples=10, deadline=None
    )
    profile: object = config.getoption(OPTION)
    if isinstance(profile, str):
        settings.load_profile(profile)
        config.option.hypothesis_profile = profile
        config.option.hypothesis_seed = None
