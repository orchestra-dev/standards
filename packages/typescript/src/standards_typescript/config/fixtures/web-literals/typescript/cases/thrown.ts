export const thrown = (reason: string): never => {
	throw new Error(reason);
};
