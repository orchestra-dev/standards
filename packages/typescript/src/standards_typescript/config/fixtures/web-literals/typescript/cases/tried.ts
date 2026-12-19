export const tried = (run: () => string, fallback: string): string => {
	try {
		return run();
	} catch {
		return fallback;
	}
};
