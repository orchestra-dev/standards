# Reviewing Python design changes

## Move an operation and its callers together

Ruff allows 12 public methods. The production class limit is 15 directly declared methods, including private and decorated methods. When extracting an operation, migrate the supported callers and tests and remove the superseded caller-facing function in the same change. Inspect references to the old name. STR001 catches trivial wrappers whose target it can resolve.

Before, a caller reaches the builder through a forwarding method:

```python
class Library:
    def build_index(self):
        return self.builder.run()

index = library.build_index()
```

After, the caller receives the builder it needs:

```python
index = builder.run()
```

## Declare both directions of a storage mapping together

Before, the reader builds `Position(line=row.start_line, column=row.start_column)` and the writer independently emits `span.start.line` and `span.start.column`. After, a mapping declares the paths `start_line ↔ span.start.line` and `start_column ↔ span.start.column` once. Verify both directions against existing rows, including null coordinates and constrained variant fields. The shared std schema capability is tracked in [std #318](https://github.com/orchestra-dev/std/issues/318).

## Select the variant before doing its work

Before, `match wire, read_varint(data):` reads a varint even when the selected arm consumes a fixed-width field. After, branch on `wire` and read a varint inside the arms that consume one. A guard can bind a lookup for the selected arm:

```python
match wire:
    case Wire.VARINT:
        return read_varint(data)
    case _ if (width := widths.get(wire)) is not None:
        return read_fixed(data, width)
    case _:
        return unsupported(wire)
```

## Make traversal and failure visible

Before, `accumulate(range(size), advance)` discards every range value while a separate helper computes the real stopping condition. After, the application iterates the decoded fields or consumes the codec's typed result. In the reader implementation, identify what advances a read, what ends it, and where an error reaches the caller. Exercise empty, truncated and multi-field input. The choice of iteration construct depends on the reader.

## Use shared codecs at format boundaries

Before, application code implements varints, lengths, fixed-width reads and typed message construction together. After, the shared codec consumes the bytes using the application's declared message schema. Application code interprets the decoded SCIP ranges. Exercise the codec with a real index and malformed input. The proposed protobuf decoder is tracked in [std #317](https://github.com/orchestra-dev/std/issues/317).
