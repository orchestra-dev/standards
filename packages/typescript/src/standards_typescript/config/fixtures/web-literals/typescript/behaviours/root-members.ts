type Values = ReadonlyArray<string>;

const shared = (values: Values, index: number): boolean =>
  values[index] !== undefined;

export type { Values };
export { shared };
