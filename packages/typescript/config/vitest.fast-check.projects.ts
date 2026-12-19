import type { TestProject } from "vitest/node";

export const setup = (root: Readonly<TestProject>): void => {
  const profiles = root.config.setupFiles.filter((path) =>
    path.endsWith("/vitest.fast-check.setup.ts"),
  );
  for (const project of root.vitest.projects) {
    project.provide("fastCheck", root.config.provide.fastCheck);
    project.config.setupFiles.push(
      ...profiles.filter((profile) => !project.config.setupFiles.includes(profile)),
    );
  }
};
