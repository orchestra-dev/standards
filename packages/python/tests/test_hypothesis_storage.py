from pathlib import Path, PurePosixPath

from librarian.core.hermetic import (
    TRACKED_PROCESS,
    Isolation,
    TreeRun,
    process_limitation,
)
from std.collections import FrozenList, FrozenOrderedDict
from std.effect import Scope, Steps, do
from std.result import Ok
from std.runtime import run

from standards_python.languages.hermetic import with_hypothesis_storage


@do
def observed(tree: TreeRun) -> Steps[Path, OSError, Scope]:
    prepared = yield from with_hypothesis_storage(tree)
    assert prepared.environment.get("TMPDIR") == tree.environment.get("TMPDIR")
    location = prepared.environment.get("STANDARDS_HYPOTHESIS_HOME")
    assert location is not None
    home = Path(location)
    assert home.is_dir()
    assert home.parent == Path(tree.root)
    return home


def test_storage_is_private_to_the_tree_and_released_after_the_run(
    tmp_path: Path,
) -> None:
    environment = FrozenOrderedDict.of({
        "TMPDIR": str(tmp_path),
        "STANDARDS_HYPOTHESIS_HOME": str(tmp_path),
    })
    tree = TreeRun(
        root=PurePosixPath(tmp_path),
        command=FrozenList(("python", "-m", "pytest")),
        environment=environment,
        requested=TRACKED_PROCESS,
        isolation=Isolation.TRACKED_TREE,
        limitation=process_limitation(
            TRACKED_PROCESS, isolation=Isolation.TRACKED_TREE
        ),
    )
    work = observed(tree)
    result = work > run(core_limit=1)
    assert isinstance(result, Ok)
    assert not result.value.exists()
    assert tmp_path.is_dir()
