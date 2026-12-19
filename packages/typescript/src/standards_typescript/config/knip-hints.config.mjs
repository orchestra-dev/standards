const named = (identifier) => (typeof identifier === "string" ? identifier : identifier.source);

const knipHints = ({ configurationHints, write }) => {
  write(
    JSON.stringify(
      configurationHints.map(({ configKey, identifier, type, workspaceName }) => ({
        identifier: named(identifier),
        type,
        workspace: configKey ?? workspaceName,
      })),
    ),
  );
};

export default knipHints;
