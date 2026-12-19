import type { Values } from "#values";

const present = (values: Values, index: number): boolean =>
  values[index] !== undefined;
const first = (values: Values, index: number): string => values[index];

export { first, present };
