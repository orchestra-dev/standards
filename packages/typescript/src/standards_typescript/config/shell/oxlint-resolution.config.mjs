const isGenerated = (url, virtualUrl) =>
  virtualUrl !== "" && (url === virtualUrl || url.startsWith(`${virtualUrl}?`));

const resolution = (specifier, virtualUrl) => {
  if (specifier === "#standards/oxlint") {
    return "standard";
  }
  if (specifier === "oxlint") {
    return "oxlint";
  }
  return isGenerated(specifier, virtualUrl) ? "generated" : "other";
};

export { isGenerated, resolution };
