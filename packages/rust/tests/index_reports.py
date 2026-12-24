from hashlib import sha256
from pathlib import PurePosixPath
from typing import Final

from std.collections import FrozenList

from standards_rust.rules.resolved import (
    Diagnostic,
    Report,
    Site,
    Target,
    TargetKind,
)

SOURCE: Final = "fn sample(a: [u8; 2], k: usize) -> u8 { a[k] }\n"
DIGEST: Final = "sha256=" + sha256(SOURCE.encode()).hexdigest()


def index_at(path: PurePosixPath) -> Site:
    first = SOURCE.index("a[k]")
    return Site(
        path=path,
        line=1,
        column=first + 1,
        byte_column=first,
        end_line=1,
        end_column=first + 5,
        end_byte_column=first + 4,
    )


def evidence(site: Site, *, profile: TargetKind) -> Report:
    fallback = Diagnostic(
        site=site,
        rule="construct-expr-index",
        owner="sample",
        message="partial",
    )
    proof = Diagnostic(
        site=site,
        rule="finite-native-index-proof",
        owner="sample",
        message=f"{DIGEST}|map|scalar|1|2",
    )
    return Report(
        target=Target(
            manifest=site.path.parent / "Cargo.toml",
            source=site.path,
            profile=profile,
            features=FrozenList(),
        ),
        package="sample",
        platform="native",
        files=FrozenList((site.path,)),
        findings=FrozenList((fallback, proof)),
        allowed_macros=FrozenList(),
    )
