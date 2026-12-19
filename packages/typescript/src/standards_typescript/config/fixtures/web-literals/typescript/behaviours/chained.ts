export const chained = (load: () => Promise<string>): Promise<string> =>
	load().then((loaded) => loaded.trim());
