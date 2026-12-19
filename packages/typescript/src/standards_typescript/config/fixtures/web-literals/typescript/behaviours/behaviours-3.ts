import standard from "#standards/oxlint";
const different = { extends: [standard] };
export default { rules: different.extends[0].rules };
