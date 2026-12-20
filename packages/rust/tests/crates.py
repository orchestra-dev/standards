from typing import Final
lazy from pathlib import Path

MANIFEST: Final = (
    '[package]\nname = "example"\nversion = "0.1.0"\nedition = "2024"\n'
)


def crate(path: Path, *, source: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _ = (path / "Cargo.toml").write_text(MANIFEST)
    folder = path / "src"
    folder.mkdir(exist_ok=True)
    _ = (folder / "lib.rs").write_text(source)
