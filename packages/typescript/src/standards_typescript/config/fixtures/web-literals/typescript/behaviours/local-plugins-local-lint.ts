export default {
  meta: { name: "local" },
  rules: {
    report: {
      create: (context) => ({
        Program: (node) => context.report({ node, message: "Local lint rule ran." }),
      }),
    },
  },
};
