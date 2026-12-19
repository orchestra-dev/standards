# Rust module reports

Run `python -m standards_rust modules PROJECT` with the Standards Rust profile
installed. Set `PROJECT` to a Cargo package or workspace in a Git checkout.
The command reads tracked files from the working tree and prints a report.
Findings leave the exit status at zero. Use `--min-children N` to filter the
flattening report by the number of contributing children. The default is two,
the smallest group with more than one owner.

## Flattened exports

Each finding gives the source location, Cargo target root, module path, leaf
count and contributing child paths. Follow those paths to review which names
belong to each child. Library roots can be intentional public APIs and appear
alongside other modules. Local definitions and regrouping imports leave the
counts unchanged. A glob counts as one unresolved leaf, and the report does
not expand it.

The count uses distinct import paths and published names. It resolves
`crate`, `self`, `super`, and unqualified paths to immediate children when
the source tree establishes that relationship. An alias retains its source
path. A leading `::` or an unrelated path segment cannot match a local child.
Rust's full name resolution, including re-export chains, is outside the report.

## Single-name forwarders

A forwarder is a non-root module with one visible use declaration and one
unchanged named leaf. The report shows the existing consumer path and the
source path. When the import can move to the parent without a visible name
collision, it shows the candidate parent path. A direct path requires a public
definition and a public module chain. The report identifies the first module
whose visibility limits direct access when it can locate the source.

The parent candidate retains the existing import's target. It needs review for
Rust name resolution, documentation and compatibility with downstream
clients. Compile after a rewrite. Review an existing public import path as an
API change. The command only reads sources.

## Coverage

The report scans tracked Rust files under `src`. It skips `tests`,
`prototype`, and `prototypes` directories, along with Rust files whose stem
is `tests` or ends in `_tests`. It follows conventional module files and
inline modules from the Cargo target roots. It lists files with partial
parses and files it cannot place in the module tree.

The report omits built-in test functions and items known to require
`cfg(test)`. It uses the regular build for `cfg(not(doctest))`. The report
excludes other conditional imports and child declarations when counting
flattened exports. A forwarder must export the name in every build.
The report skips macro expansion and custom `#[path]` module locations.
Generated imports cannot enter the report, and item macros can prevent
a forwarding finding.

## Adopter evaluation

The eight-child filter reproduces the trial in
[#1056](https://github.com/orchestra-dev/standards/issues/1056). It is an
evaluation filter. The table also shows the single-name candidates from
[#1057](https://github.com/orchestra-dev/standards/issues/1057).

| Checkout | Rust files | At least eight children | Forwarders |
| --- | ---: | ---: | ---: |
| sm-decomp `320be2b7f00fef284311fa66f2c6671ae656cd0e` | 870 | 10 | 1 |
| sm-decomp `e41196deee` after the actor rewrite | 870 | 9 | 1 |
| sm-decomp `490a4f8c12` after the frame export rewrite | 869 | 9 | 0 |
| Conductor `90dd99f69c1392a6a28aa587a2e60b578a0383a1` | 148 | 0 | 0 |
| Weft `5b99b00ddcb30fb110f5e14a16afe38ada464667` | 10 | 0 | 0 |

The baseline report lists 32 sm-decomp files and 19 Conductor files with
unverified module paths. All five samples parsed completely.

The initial sm-decomp findings include Ceres, player appearance and movement,
intro, flashback, and room doors. HUD, Play, Tilemap, and Save Files are library
roots. Those roots are API boundaries and need review before drawing any
conclusion from their counts. Room doors is the non-root finding closest to
the trial filter, with eight children and 46 leaves. Ceres has 43 children and
256 leaves. The prototype counted 257, including `types::ceres_shaft::ShaftView`
from an external crate.

The actor rewrite removes the Ceres finding and gives boss, door, vent, shaft
and warning behaviour their own paths. The frame rewrite moves
`room_tiles::ShaftBackground` to `production::played::ShaftBackground` and
keeps the encoder restricted. `cargo check --locked --workspace --all-targets`
passed at `490a4f8c12`, including the Game and Verify targets that use the
new path. Conductor's default report includes one crate root. Its install crate
publishes four names from two children as its public API. Weft has no
candidates at the default. The samples leave any enforcement threshold open.
