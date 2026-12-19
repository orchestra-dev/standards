from pathlib import Path
from typing import Final

FIXTURES: Final = (
    Path(__file__).resolve().parents[2]
    / "packages/typescript/src/standards_typescript/config/fixtures/web-literals/checks"
)


def web_fixture(name: str) -> str:
    return (FIXTURES / name).read_bytes().decode()
