export const defer = (task: () => void): void => {
	queueMicrotask(task);
};
