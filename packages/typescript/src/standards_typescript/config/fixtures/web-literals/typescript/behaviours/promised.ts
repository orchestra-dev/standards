export const promised = (value: string): Promise<string> =>
	new Promise((resolve) => {
		resolve(value);
	});
