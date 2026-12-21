# Inspect a Cargo workspace

Run `python -m standards_rust inventory PROJECT OUTPUT` from a Standards environment.
Use a separate output directory for each run. The command writes Cargo logs there
and replaces inventory.json only after every build and evidence check succeeds.
The inventory includes audit findings that the Rust profile leaves unenforced.

To check selected rules, repeat `--check` once per rule.

```sh
python -m standards_rust inventory PROJECT OUTPUT --jobs 4 \
    --check bool-storage --check numeric-choice --check serde-bool-codec
```

This form prints one JSON object to stdout. It contains the actual job count,
the number of compiler reports, the requested rules and their distinct project
findings. Paths are relative to the project. This is a direct compiler audit.
The regular Standards run applies project exceptions. The selected audit
skips writing the full inventory and leaves an existing inventory untouched.

The command returns zero for a complete inventory or a clean selection. A finding
in the selection or a failure to establish coverage returns a nonzero status.
Always check the status before using the output. A previous inventory may still
exist after a failure.

Both forms reserve shared CPU slots. `--jobs N` limits Cargo to at most N slots.
Without a limit the command takes the available slots. It waits for one when
all slots are busy. Regular Standards runs use the runner's allocation.

The driver requires the pinned nightly compiler and its rustc development
components. A workspace toolchain must select the same compiler. Cargo checks
all workspace targets with default features and again with all features when
the workspace declares any. The command checks each report against Cargo's
target, manifest, profile and enabled features. It prints separate elapsed
times to stderr for compiling the driver, building each configuration, checking
its evidence and writing the report.

## Data review

See [Rust data guarantees](rust-models.md) for the decisions to make at
each site. Select any of the following compiler findings with `--check`.

| Inventory check | Evidence to inspect |
| --- | --- |
| `model-split-choice` | Different methods of one enum supply arguments to one call |
| `model-parallel-sequences` | A record contains multiple growable lists |
| `model-enum-search` | An iterator searches by equality on an enum |
| `model-test-sequence` | A test record holds a potentially empty list of steps, frames, actions or cuts |
| `model-encoded-field` | A string field is parsed after construction |
| `model-quantity-limits` | One newtype uses both wrapping and saturating arithmetic |
| `model-optional-cases` | A record carries several optional fields |
| `model-text-identity` | A string wrapper has a public constructor field |
| `construct-expr-cast` | A cast lacks proof of lossless widening in a public constant helper |
| `model-derived-field` | An enum field is compared to a choice computed by a branch |

The `model-` reports select candidates for review. Each needs a caller and a
behavioral test to establish the relationship. The cast check uses compiler
evidence at the exact expression. A cast in uncompiled code retains the
source diagnostic. `zip-pairs-by-position` checks the types of both sequences
and permits equal-length arrays and `Option::zip`.
