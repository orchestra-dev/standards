import re
from re import IGNORECASE, MULTILINE
from typing import Final

TYPESCRIPT: Final = re.compile(
    r"^language: *typescript *$",
    IGNORECASE | MULTILINE,
)


def tsx_twin(rule: str) -> str:
    return TYPESCRIPT.sub("language: tsx", rule)
