from pathlib import Path
from typing import Final

FIXTURES: Final = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "packages/typescript/src/standards_typescript/config/fixtures/web-literals/typescript"
)


def web_fixture(name: str) -> str:
    return (FIXTURES / name).read_bytes().decode()
