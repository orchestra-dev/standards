import ast
import tokenize
from argparse import ArgumentParser
from itertools import combinations
from pathlib import Path
from sys import stdout
from typing import Final
lazy from collections.abc import Iterator

from std.collections import FrozenOrderedSet

MIN_SHARED: Final = 5
MIN_PERCENT: Final = 80

type Fields = FrozenOrderedSet[tuple[str, str]]


def declarations(path: Path) -> Iterator[tuple[str, Fields]]:
    with tokenize.open(path) as source:
        tree = ast.parse(source.read(), filename=str(path))
    for node in (
        item for item in ast.walk(tree) if isinstance(item, ast.ClassDef)
    ):
        fields = FrozenOrderedSet(
            (field.target.id, ast.unparse(field.annotation))
            for field in node.body
            if isinstance(field, ast.AnnAssign)
            and isinstance(field.target, ast.Name)
        )
        if len(fields) >= MIN_SHARED:
            yield f"{path}:{node.lineno} {node.name}", fields


def report(root: Path) -> Iterator[str]:
    classes = (
        entry
        for path in sorted(root.rglob("*.py"))
        for entry in declarations(path)
    )
    for (left, first), (right, second) in combinations(classes, 2):
        shared = first & second
        if len(shared) < MIN_SHARED or 100 * len(shared) < MIN_PERCENT * max(
            len(first), len(second)
        ):
            continue
        yield f"{left} / {right}\n"
        for label, members in (
            ("shared", shared),
            ("first only", first - shared),
            ("second only", second - shared),
        ):
            details = ", ".join(
                f"{name}: {annotation}" for name, annotation in sorted(members)
            )
            yield f"  {label}: {details}\n"


if __name__ == "__main__":
    parser = ArgumentParser(description="Review overlapping class fields")
    _ = parser.add_argument("source", help="Python source directory")
    root = Path(parser.parse_args().source)
    if not root.is_dir():
        parser.error(f"{root} is not a directory")
    stdout.writelines(report(root))
