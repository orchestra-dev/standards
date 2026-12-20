from functools import partial
from importlib.metadata import distributions
from os import getenv
from shutil import rmtree
from typing import Final, Protocol, runtime_checkable

import pytest
lazy from checks.runtime.adapters import completed
lazy from hypothesis import settings
lazy from hypothesis.configuration import set_hypothesis_home_dir
lazy from std.files import allocate_directory

OPTION: Final = "--standards-hypothesis-profile"
STORAGE: Final = "HYPOTHESIS_STORAGE_DIRECTORY"


@runtime_checkable
class HypothesisOptions(Protocol):
    hypothesis_profile: str | None
    hypothesis_seed: int | str | None


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(OPTION, choices=("fast", "full", "mutation", "explore"))


def register_profiles(profile_namespace: str) -> None:
    base = settings(
        parent=settings.get_profile("default"),
        derandomize=True,
        database=None,
        deadline=200,
    )
    settings.register_profile(
        f"{profile_namespace}fast", parent=base, max_examples=50
    )
    settings.register_profile(
        f"{profile_namespace}full", parent=base, max_examples=1000
    )
    settings.register_profile(
        f"{profile_namespace}mutation",
        parent=base,
        max_examples=10,
        deadline=None,
    )
    settings.register_profile(
        "standards-explore",
        parent=base,
        max_examples=10_000,
        derandomize=False,
        deadline=None,
    )


def isolate_storage(config: pytest.Config, *, profile: str | None) -> None:
    source = STORAGE if profile == "explore" else "STANDARDS_HYPOTHESIS_HOME"
    if directory := getenv(source):
        set_hypothesis_home_dir(directory)
    else:
        allocation = allocate_directory(prefix="standards-hypothesis-")
        match completed(allocation.merged()):
            case OSError() as error:
                raise error
            case scratch:
                config.add_cleanup(partial(rmtree, scratch, ignore_errors=True))
                set_hypothesis_home_dir(scratch)
    config.add_cleanup(reset_storage)


def reset_storage() -> None:
    set_hypothesis_home_dir(None)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    if not any(distributions(name="hypothesis")):
        return
    value: object = config.getoption(OPTION)
    profile = value if isinstance(value, str) else None
    profile_namespace = "standards-" if profile is not None else ""
    isolate_storage(config, profile=profile)
    register_profiles(profile_namespace)
    if profile is None:
        return
    selected = profile_namespace + profile
    settings.load_profile(selected)

    select_options(config.option, name=selected)


def select_options(options: object, *, name: str) -> None:
    match options:
        case HypothesisOptions():
            pass
        case _:
            return
    if options.hypothesis_profile == name and options.hypothesis_seed is None:
        return
    options.hypothesis_profile = name
    options.hypothesis_seed = None
