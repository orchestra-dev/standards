const modes = {
	fast: { runs: 10 },
	full: {runs:1000},
	mutation: { runs: 10, seed: 42 },
} as const;
