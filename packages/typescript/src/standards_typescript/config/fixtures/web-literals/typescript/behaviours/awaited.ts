export const awaited = async (load: () => Promise<string>): Promise<string> => {
	const loaded = await load();
	return loaded;
};
