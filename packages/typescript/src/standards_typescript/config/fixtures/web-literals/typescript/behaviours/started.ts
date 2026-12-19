export const start = (load: () => Promise<void>): void => {
	load();
};
