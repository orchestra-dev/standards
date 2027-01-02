from typing import Final, final, override
lazy from collections.abc import Iterable

from std.collections import FrozenList
from std.record import record

DOT: Final = "."


@final
@record
class ModuleName:
    parts: FrozenList[str]

    @override
    def __str__(self) -> str:
        return DOT.join(self.parts)

    def top(self) -> str:
        return next(iter(self.parts), "")

    def within(self, root: ModuleName) -> bool:
        return self.parts[: len(root.parts)] == root.parts

    def parent(self, levels: int) -> ModuleName:
        return ModuleName(parts=self.parts[: len(self.parts) - levels])

    def child(self, name: ModuleName) -> ModuleName:
        return ModuleName(parts=FrozenList(*self.parts, *name.parts))


def module_name(text: str) -> ModuleName:
    return ModuleName(
        parts=FrozenList.of(part for part in text.split(DOT) if part),
    )


def within(module: ModuleName, *, roots: Iterable[ModuleName]) -> bool:
    return any(module.within(root) for root in roots)
