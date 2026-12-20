interface Display { readonly label: string; }
const label = (item: Display): string => item.label;
const lookup = (book: Readonly<Record<string, string>>, key: string): string => book[key] ?? "";
const clean = (name: string): string => {
  const trimmed = name.trim();
  return trimmed.toLowerCase();
};

export { clean, label, lookup };
