const present = (values: ReadonlyArray<string>, index: number): boolean =>
  values[index] !== undefined;
const first = (values: ReadonlyArray<string>, index: number): string => values[index];
export { first, present };
