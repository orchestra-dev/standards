import { Clock, Effect, Random } from "effect";

const loaded = (load: () => Promise<string>): Effect.Effect<string, string> =>
	Effect.tryPromise({ catch: () => "unloaded", try: load });
const stamped: Effect.Effect<number> = Clock.currentTimeMillis;
const rolled: Effect.Effect<number> = Random.next;

export { loaded, rolled, stamped };
