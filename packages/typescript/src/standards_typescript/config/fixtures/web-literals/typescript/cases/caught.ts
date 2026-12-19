import { Effect } from "effect";

export const caught = (run: () => string): Effect.Effect<string> =>
	Effect.try({ catch: () => "failed", try: run }).pipe(
		Effect.catch(() => Effect.succeed("fallback")),
	);
