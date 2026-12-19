const evaluated = (config, visited = new Set()) => {
  if (typeof config !== "object" || config === null || visited.has(config)) {
    return [];
  }
  visited.add(config);
  const parents = Array.isArray(config.extends) ? config.extends : [];
  return [config, ...parents.flatMap((parent) => evaluated(parent, visited))];
};

const settings = ({ categories, overrides, rules }) => ({ categories, overrides, rules });

export const inspection = (config, standard) => {
  const projectConfigs = evaluated(config);
  const standardConfigs = evaluated(standard);
  return {
    extendsStandard: projectConfigs.includes(standard),
    project: projectConfigs
      .filter((member) => !standardConfigs.includes(member))
      .map((member) => settings(member)),
    standard: standardConfigs.map((member) => settings(member)),
  };
};
