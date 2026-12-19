type Task = { readonly tag: "pending" } | { readonly tag: "done" };
interface Named { readonly name: string; }

const label = (task: Task): string => {
  switch (task.tag) {
    case "pending": {
      return "waiting";
    }
    case "done": {
      return "finished";
    }
  }
};

const total = (first: number, second: number, third: number, fourth: number): number =>
  first + second + third + fourth;

const rename = (item: Named, name: string): Named => ({
  ...item,
  name,
});

const read = (value: unknown): string => typeof value === "string" ? value : "";
const FIRST = 0;
const first = (value: ReadonlyArray<string>): string => value[FIRST] ?? "";

const enabled = (rows: ReadonlyArray<ReadonlyArray<string>>): boolean => {
  for (const row of rows) {
    for (const item of row) {
      if (item.startsWith("a")) {
        return item.endsWith("z");
      }
    }
  }
  return false;
};

export { enabled, first, label, read, rename, total };
