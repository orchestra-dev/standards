export const reached = (): Promise<Response> =>
	globalThis.fetch("/");
