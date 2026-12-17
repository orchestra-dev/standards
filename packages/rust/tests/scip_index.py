from pathlib import PurePosixPath


def varint(value: int) -> bytes:
    if value < 0x80:
        return bytes((value,))
    return bytes(((value & 0x7F) | 0x80,)) + varint(value >> 7)


def tagged(number: int, wire: int) -> bytes:
    return varint(number << 3 | wire)


def sized(number: int, payload: bytes) -> bytes:
    return tagged(number, 2) + varint(len(payload)) + payload


def number(field: int, value: int) -> bytes:
    return tagged(field, 0) + varint(value)


def occurrence(line: int, column: int, name: str, roles: int = 0) -> bytes:
    span = b"".join(map(varint, (line, column, column + 1)))
    return sized(1, span) + sized(2, name.encode()) + number(3, roles)


def document(path: PurePosixPath, *occurrences: bytes) -> bytes:
    return sized(1, path.as_posix().encode()) + b"".join(
        sized(2, found) for found in occurrences
    )
