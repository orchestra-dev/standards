export const returned = async (
	load: () => Promise<number>,
): Promise<number> => load();
