lazy from pathlib import Path, PurePosixPath

from standards_python.languages.sourced import project_index
from standards_python.rules.scans import Selection
lazy from standards_python.rules.type_applications import IndexSymbols


def in_memory(root: Path) -> Selection:
    index = project_index(root)

    def for_file(_path: PurePosixPath) -> IndexSymbols:
        return index

    return Selection(index=for_file)
