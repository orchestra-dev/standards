import { Data, Effect } from "effect";

export class Failed extends Data.TaggedError("Failed")<{
	readonly reason: string;
}> {}

export const failed = (reason: string): Effect.Effect<never, Failed> =>
	Effect.fail(new Failed({ reason }));
