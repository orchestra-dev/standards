import { Effect } from "effect";

export const adapted = (
  load: (name: string) => Promise<string>,
  name: string,
): Effect.Effect<string, string> =>
  Effect.tryPromise({ catch: () => "unloaded", try: () => load(name) });
