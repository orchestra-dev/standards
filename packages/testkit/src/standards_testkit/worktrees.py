from pathlib import Path
lazy from collections.abc import Mapping

import pygit2


def write(folder: Path, *, files: Mapping[str, str]) -> None:
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (folder / path).write_text(text, encoding="utf-8", newline="\n")


def track(path: Path) -> None:
    found = pygit2.discover_repository(str(path.parent))
    if not found:
        return
    repo = pygit2.Repository(found)
    index = repo.index
    index.add(
        path.resolve().relative_to(Path(repo.workdir).resolve()).as_posix(),
    )
    index.write()


def tracked(root: Path) -> None:
    index = pygit2.Repository(str(root)).index
    index.add_all()
    index.write()


def repository(tmp_path: Path) -> Path:
    (tmp_path / "logs").mkdir()
    _ = pygit2.init_repository(str(tmp_path / "work"))
    return tmp_path / "work"


def held(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def tracked_project(root: Path, *, files: Mapping[str, str]) -> Path:
    _ = pygit2.init_repository(str(root))
    write(root, files=files)
    tracked(root)
    return root
