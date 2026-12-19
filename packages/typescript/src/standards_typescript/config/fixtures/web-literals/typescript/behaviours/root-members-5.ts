import type { Values } from "#values";

export const present = (values: Values, index: number): boolean =>
  values[index] !== undefined;
