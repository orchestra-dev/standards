interface Tagged {
  readonly _tag: string;
}

export const tag = (value: Tagged): string => value._tag;
