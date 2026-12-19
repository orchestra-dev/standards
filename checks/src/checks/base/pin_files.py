from typing import Final

PYTHON_VERSION: Final = ".python-version"
PYPROJECT: Final = "pyproject.toml"
PYTHON_LOCK: Final = "uv.lock"
NPM_MANIFEST: Final = (
    "packages/typescript/src/standards_typescript/config/tools/package.json"
)
NPM_LOCK: Final = "packages/typescript/src/standards_typescript/config/tools/package-lock.json"
STANDALONE: Final = "checks.toml"
PIN_FILES: Final = (
    PYTHON_VERSION,
    PYPROJECT,
    PYTHON_LOCK,
    NPM_MANIFEST,
    NPM_LOCK,
    STANDALONE,
)
