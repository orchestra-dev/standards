import { Effect } from "effect";

const trimmed = (value: string): Effect.Effect<string> =>
  Effect.map(Effect.succeed(value), (text) => text.trim());

const each = (
  values: ReadonlyArray<string>,
): Effect.Effect<ReadonlyArray<string>> =>
  Effect.forEach(values, (value) => Effect.succeed(value.trim()));

export { each, trimmed };
