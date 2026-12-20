const joined = (text: string): string => [
  text,
].join("");

const emit = (write: (text: string) => void): void => {
  write("item");
};

export { emit, joined };
