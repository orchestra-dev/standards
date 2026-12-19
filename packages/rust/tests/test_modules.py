from pathlib import PurePosixPath

from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping

from standards_rust.rules.module_analysis import (
    ModuleReport,
    Restricted,
    analyze_modules,
)
from standards_rust.rules.sources import rust_source


def report(files: OrderedMapping[str, str]) -> ModuleReport:
    return analyze_modules(
        FrozenOrderedDict(
            (PurePosixPath(path), rust_source(code))
            for path, code in files.items()
        ),
        roots=FrozenList((PurePosixPath("src/lib.rs"),)),
    )


def test_flattening_preserves_owners_after_regrouping_and_local_items() -> None:
    common = FrozenOrderedDict.of({
        "src/scene/boss.rs": "pub struct Fight; pub struct Flight;",
        "src/scene/door.rs": "pub struct Door; pub struct Lock;",
        "src/scene/warning.rs": "pub struct Warning;",
    })
    first = report(
        common
        | FrozenOrderedDict.of({
            "src/lib.rs": "pub mod scene;",
            "src/scene.rs": """
            mod boss;
            mod door;
            mod warning;
            pub use self::boss::{Fight, Flight as Motion};
            pub(crate) use crate::scene::door::{Door, /* documented */ Lock};
            pub use warning::*;
            pub use external::door::Outside;
            pub use ::door::Elsewhere;
        """,
        })
    )
    regrouped = report(
        common
        | FrozenOrderedDict.of({
            "src/lib.rs": "pub mod scene;",
            "src/scene.rs": """
            mod boss;
            mod door;
            mod warning;
            struct Local;
            pub use {self::boss::{Fight, Flight as Motion},
                     super::scene::warning::*};
            pub(in crate::scene) use self::{door::Door, door::{Lock}};
            pub use {external::door::Outside, ::door::Elsewhere};
        """,
        })
    )
    assert first.flattening == regrouped.flattening
    (finding,) = first.flattening
    assert finding.path == PurePosixPath("src/scene.rs")
    assert FrozenList(map(str, finding.children)) == FrozenList((
        "crate::scene::boss",
        "crate::scene::door",
        "crate::scene::warning",
    ))
    assert finding.leaves == 5
    assert finding.globs == 1


def test_single_export_uses_parent_without_publishing_encoder() -> None:
    found = report(
        FrozenOrderedDict.of({
            "src/lib.rs": "pub mod played; mod encoder { pub enum Background {} }",
            "src/played.rs": "pub mod tiles; pub mod frame {}",
            "src/played/tiles.rs": """
            //! The old path.
            #[doc = "Frame output"]
            pub use crate::{encoder::{Background}};
            #[cfg(test)]
            mod tests { fn helper() {} }
            #[cfg(all(test, feature = "fixture"))]
            fn fixture() {}
            #[test]
            fn report() {}
        """,
        })
    ).forwarders
    (forwarding,) = found
    assert str(forwarding.consumer) == "crate::played::tiles::Background"
    assert str(forwarding.target) == "crate::encoder::Background"
    assert str(forwarding.alternatives.parent) == "crate::played::Background"
    assert isinstance(forwarding.alternatives.direct, Restricted)
    assert str(forwarding.alternatives.direct.owner) == "crate::encoder"


def test_no_forwarder_after_boundary_repair() -> None:
    repaired = report(
        FrozenOrderedDict.of({
            "src/lib.rs": "pub mod played; mod encoder { pub enum Background {} }",
            "src/played.rs": """
            pub use crate::encoder::Background;
            pub mod warning {}
            pub mod frame {}
        """,
        })
    )
    assert repaired.forwarders == FrozenList()
    assert repaired.flattening == FrozenList()


def test_forwarder_requires_a_single_unconditional_unchanged_name() -> None:
    found = report(
        FrozenOrderedDict.of({
            "src/lib.rs": """
            pub use source::Background;
            pub mod source { pub struct Background; }
            pub mod renamed { pub use crate::source::Background as Image; }
                pub mod explicit_alias { pub use crate::source::Background as Background; }
                pub mod grouped { pub use crate::source::{Background, Other}; }
            pub mod glob { pub use crate::source::*; }
            pub mod prelude { pub use crate::source::Background; }
            pub mod generated { include!("exports.rs"); }
            pub mod conditional {
                #[cfg(feature = "bitmap")]
                pub use crate::source::Background;
            }
            #[cfg(feature = "extra")]
            pub mod feature { pub use crate::source::Background; }
            pub mod alternatives {
                #[cfg(unix)]
                pub use crate::source::Background;
                #[cfg(windows)]
                pub use crate::source::Other as Background;
            }
            pub(crate) mod restricted {
                pub(crate) use crate::source::Background;
            }
            pub mod ordinary { pub use crate::source::Background; }
        """,
        })
    ).forwarders
    restricted, ordinary = found
    assert str(ordinary.consumer) == "crate::ordinary::Background"
    assert str(ordinary.target) == "crate::source::Background"
    assert ordinary.alternatives.direct == ordinary.target
    assert ordinary.alternatives.parent is None
    assert str(restricted.consumer) == "crate::restricted::Background"
    assert restricted.alternatives.parent is None
    assert restricted.alternatives.direct == restricted.target


def test_roots_are_visible_and_partial_sources_do_not_look_empty() -> None:
    result = report(
        FrozenOrderedDict.of({
            "src/lib.rs": """
            pub mod first { pub struct One; }
            pub mod second { pub struct Two; }
            pub use first::One;
            pub use second::Two;
            pub mod broken;
        """,
            "src/broken.rs": "pub use crate::first::One; fn broken( {",
            "src/orphan.rs": "pub use crate::first::One;",
        })
    )
    (finding,) = result.flattening
    assert str(finding.module) == "crate"
    assert result.forwarders == FrozenList()
    assert result.partial_files == FrozenList((PurePosixPath("src/broken.rs"),))
    assert result.unmapped_files == FrozenList((
        PurePosixPath("src/orphan.rs"),
    ))


def test_small_facade_and_large_single_owner_do_not_flatten() -> None:
    result = report(
        FrozenOrderedDict.of({
            "src/lib.rs": """
            pub mod ordinary { pub mod warnings {} pub mod doors {} }
            mod implementation { pub enum Event { A, B, C, D, E, F } }
            pub use implementation::Event;
        """,
        })
    )
    assert result.flattening == FrozenList()
    assert result.forwarders == FrozenList()


def test_parent_path_requires_a_known_definition_and_no_name_collision() -> (
    None
):
    found = report(
        FrozenOrderedDict.of({
            "src/lib.rs": """
            mod encoders { pub struct Present; }
            pub mod api {
                #[cfg(test)]
                struct Present;
                pub mod wrapper { pub use crate::encoders::Present; }
                pub mod missing { pub use crate::encoders::Generated; }
            }
        """,
        })
    ).forwarders
    present, generated = found
    assert str(present.consumer) == "crate::api::wrapper::Present"
    assert present.alternatives.parent is None
    assert str(generated.consumer) == "crate::api::missing::Generated"
    assert generated.alternatives.parent is None
