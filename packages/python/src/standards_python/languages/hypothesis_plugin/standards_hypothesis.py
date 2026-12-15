from importlib.metadata import distributions
from typing import Final

import pytest
lazy from hypothesis import settings

OPTION: Final = "--standards-hypothesis-profile"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(OPTION, choices=("fast", "full", "mutation"))


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    if not any(distributions(name="hypothesis")):
        return

    profile: object = config.getoption(OPTION)
    # Project conftests can register the same public names during collection.
    prefix = "standards-" if isinstance(profile, str) else ""
    base = settings(
        parent=settings.get_profile("default"),
        derandomize=True,
        database=None,
        deadline=200,
    )
    settings.register_profile(f"{prefix}fast", parent=base, max_examples=50)
    settings.register_profile(f"{prefix}full", parent=base, max_examples=1000)
    settings.register_profile(
        f"{prefix}mutation", parent=base, max_examples=10, deadline=None
    )
    if not isinstance(profile, str):
        return
    selected = prefix + profile
    settings.load_profile(selected)
    config.option.hypothesis_profile = selected
    config.option.hypothesis_seed = None
