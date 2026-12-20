# Run a command once per changed case

A project can use a single `[[check]]` to run a visitor for each replay, witness or fault. Set `cases` to the name of a tracked TOML file relative to the part. The planner reads this file from the Git snapshot. Planning and ordinary verification never start the visitor.

## Declare the runner

For example, add this check in the part's `checks.toml`.

```toml
[[check]]
name = "played"
command = ["tools/visitor", "played"]
cases = "runs.toml"
paths = ["src/engine", "tools/replay"]
reads = ["shared/lock.toml"]
```

In this example, runs.toml contains one table per case.

```toml
[[case]]
name = "vents"
arguments = ["5/12-20", "fixtures/vents.bin"]
paths = ["fixtures/vents.bin"]

[[case]]
name = "raster"
paths = ["fixtures/raster.bin"]
```

The two units are `played.vents` and `played.raster`. The first runs `tools/visitor played 5/12-20 fixtures/vents.bin`. The second runs `tools/visitor played raster`. An omitted argument list passes the case name. Each argument is a separate word without shell interpretation. Names start with a lowercase letter and contain lowercase letters, digits and hyphens. Use a stable name even when the selector contains slashes or spaces.

## Identify all inputs

Each case inherits the command's pinned tools and shared inputs. Both tables resolve `paths` from the part and `reads` from the repository root. The runner automatically includes the executable when the command specifies its relative path. For an interpreter or launcher on the search path, declare its pin in `tools` and the runner sources in the shared inputs. Omitting all paths and reads for a relative visitor covers the whole part.

Give the complete set of files each case reads, including shared code, configuration and reference data. If the visitor opens the entire manifest, include it in `paths` too. Keep whole-part coverage when the dependencies are uncertain. A case that uses changing data outside the repository needs a tracked representation of that input before its pass can be reused safely.

Changing only the vents fixture reruns `played.vents`. Changing the visitor or engine reruns both cases. Reordering cases in a manifest used only for planning preserves their keys when the inputs are explicit. If the manifest or check declaration changes during a case, the run withholds its pass.

## Report each difference

Write one line beginning with `checks-finding:` for each difference. Visit every field before returning failure. Other lines remain in the log.

```text
checks-finding: map expected 03, found 04
checks-finding: raster expected 05, found 06
```

Both lines appear as individual findings in the case result. A finding fails the case even when the visitor exits successfully. A nonzero exit without findings also fails. Other cases can still record their passes. Ordinary commands keep their existing log and exit-status handling.
