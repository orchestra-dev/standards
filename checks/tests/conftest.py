from pathlib import Path

import pytest
from standards_testkit.runner import copied, indexed


@pytest.fixture(scope="session")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return indexed(tmp_path_factory.mktemp("indexed"))


@pytest.fixture
def work(tmp_path: Path, template: Path) -> Path:
    return copied(template, to=tmp_path)
