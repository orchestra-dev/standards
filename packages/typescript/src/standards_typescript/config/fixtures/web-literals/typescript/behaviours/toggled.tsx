import { useCallback, useState } from "react";
import { AsyncResult } from "effect/reactivity";
import type { ReactElement } from "react";
import { greeting } from "./greeting.ts";
import { useAtomValue } from "@effect/atom-react";

export const Toggled = (): ReactElement => {
	const [hidden, setHidden] = useState(false);
	const hide = useCallback(() => {
		setHidden(true);
	}, []);
	return (
		<button hidden={hidden} onClick={hide} type="button">
			{AsyncResult.getOrElse(useAtomValue(greeting), () => "")}
		</button>
	);
};
