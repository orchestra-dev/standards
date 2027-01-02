from enum import StrEnum, auto
from pathlib import PurePosixPath
from typing import Final

from std.record import record

SKILLS: Final = PurePosixPath(".agents/skills")
PREFIX: Final = "standards-"


class Topic(StrEnum):
    NAMING = auto()
    IMMUTABILITY = auto()
    CONTROL_FLOW = auto()
    FUNCTIONS = auto()
    TYPES = auto()
    ERRORS = auto()
    IMPORTS = auto()
    LAYERS = auto()
    COLLECTIONS = auto()
    TEXT = auto()
    TESTS = auto()
    COMMENTS = auto()
    MODULES = auto()


class Reach(StrEnum):
    EVERYWHERE = auto()
    CORE = auto()


@record
class Guided:
    note: str
    topic: Topic
    reach: Reach = Reach.EVERYWHERE


def topic_named(text: str) -> Topic | None:
    return next((topic for topic in Topic if spelled(topic) == text), None)


def spelled(topic: Topic) -> str:
    return topic.replace("_", "-")


def generated(path: PurePosixPath) -> bool:
    inside = path.is_relative_to(SKILLS)
    match path.relative_to(SKILLS).parts if inside else ():
        case (folder, _, *_):
            return folder.startswith(PREFIX)
        case _:
            return False
