from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Final
lazy from collections.abc import Container, Sequence

from librarian.core.holds import Aspect, Read, digested, read_digests, unit_key
from librarian.core.keys import Key
from librarian.core.selection import Exactly
from librarian.core.units import InFile, Local, RuleFile, RuleTool, Unit, Whole
from pydantic import StringConstraints, TypeAdapter, ValidationError
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.keys import Snapshot
lazy from librarian.core.reaches import UnitKey
lazy from librarian.core.tree import File
lazy from librarian.core.units import Check, Subject
lazy from librarian.shell.interfaces.library import Keys

type Address = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{128}$")]
type StoredKey = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
type Rows = FrozenOrderedDict[Address, StoredKey]
ROWS: Final = TypeAdapter(Rows)


def remembered(path: Path) -> Rows:
    try:
        checksum, _, payload = path.read_bytes().partition(b"\n")
        if checksum != sha256(payload).hexdigest().encode():
            return FrozenOrderedDict()
        return ROWS.validate_json(payload)
    except OSError, ValidationError:
        return FrozenOrderedDict()


def remember(path: Path, rows: Rows) -> None:
    payload = ROWS.dump_json(rows)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as folder:
            written = Path(folder) / path.name
            _ = written.write_bytes(
                sha256(payload).hexdigest().encode() + b"\n" + payload
            )
            _ = written.replace(path)
    except OSError:
        return


def present(file: File, snapshot: Snapshot) -> bool:
    return (
        file.path in snapshot.files
        and file.path not in snapshot.syntax_errors
        and snapshot.tree.nodes.get(file.path) == file
    )


def rule_reads(check: Check, snapshot: Snapshot) -> FrozenList[Read] | None:
    if (
        not isinstance(check.reach, Local)
        or check.tool.configs
        or check.tool.scans
        or not all(
            isinstance(setting.of, Exactly)
            and present(setting.of.file, snapshot)
            for setting in check.config
        )
    ):
        return None
    config = FrozenList(
        Read(selection=setting, aspect=Aspect.BODY) for setting in check.config
    )
    match check.rule:
        case RuleTool():
            return config
        case RuleFile(file=file) if present(file, snapshot):
            return FrozenList((
                *config,
                Read(selection=Exactly(file=file), aspect=Aspect.BODY),
            ))
        case _:
            return None


def coordinates(
    units: Sequence[Unit], *, names: Container[str], snapshot: Snapshot
) -> FrozenOrderedDict[Unit, Address]:
    checks = FrozenOrderedSet(
        unit.check for unit in units if unit.check.tool.name in names
    )
    rows = FrozenOrderedDict(
        (check, reads)
        for check in checks
        if (reads := rule_reads(check, snapshot)) is not None
    )
    subjects = FrozenOrderedSet(
        unit.subject
        for unit in units
        if isinstance(unit.subject, InFile) and unit.check in rows
    )
    columns = FrozenOrderedDict(
        (
            subject,
            Read(selection=Exactly(file=subject.file), aspect=Aspect.BODY),
        )
        for subject in subjects
        if present(subject.file, snapshot)
    )
    reads = FrozenOrderedSet(
        read for row in rows.values() for read in row
    ) | FrozenOrderedSet(columns.values())
    digests = read_digests(FrozenList(reads), snapshot=snapshot)
    stamps = FrozenOrderedDict(
        (
            check,
            unit_key(
                Unit(check=check, subject=Whole()),
                reads=digested(row, digests=digests),
                pins=snapshot.pins,
            ),
        )
        for check, row in rows.items()
    )
    file_stamps = FrozenOrderedDict[Subject, Key](
        (subject, digest)
        for subject, read in columns.items()
        if (digest := digests.get(read)) is not None
    )
    return FrozenOrderedDict(
        (unit, stamp + file_stamp)
        for unit in units
        if (stamp := stamps.get(unit.check)) is not None
        and (file_stamp := file_stamps.get(unit.subject)) is not None
    )


def file_keys(
    units: Sequence[Unit], *, names: Container[str], keys: Keys, path: Path
) -> FrozenOrderedDict[Unit, UnitKey]:
    cells = coordinates(units, names=names, snapshot=keys.session)
    if not cells:
        return keys.unit_keys(units)
    previous = remembered(path)
    hits = FrozenOrderedDict[Unit, UnitKey](
        (unit, Key(found))
        for unit, cell in cells.items()
        if (found := previous.get(cell)) is not None
    )
    missing = FrozenList(unit for unit in units if unit not in hits)
    if not missing:
        return hits
    result = hits | keys.unit_keys(missing)
    if len(hits) != len(cells):
        remember(
            path,
            FrozenOrderedDict(
                (cell, value)
                for unit, cell in cells.items()
                if isinstance(value := result.get(unit), str)
            ),
        )
    return result
