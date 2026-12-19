import { Data } from "effect";

class Missing extends Data.TaggedError("Missing")<{
	readonly path: string;
}> {}

export const owned = (value: unknown): boolean => value instanceof Missing;
