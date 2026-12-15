import type { TestProject } from "vitest/node";

export const setup = (root: Readonly<TestProject>): void => {
  const profile = root.config.setupFiles.findLast((path) =>
    path.endsWith("/vitest.fast-check.setup.ts"),
  );
  if (profile === undefined) {
    throw new Error("The shared fast-check setup is missing.");
  }

  for (const project of root.vitest.projects) {
    project.provide("fastCheckRuns", root.config.provide.fastCheckRuns);
    if (!project.config.setupFiles.includes(profile)) {
      project.config.setupFiles.push(profile);
    }
  }
};
