import { Atom } from "effect/reactivity";
import { BrowserKeyValueStore } from "@effect/platform-browser";

const runtime = Atom.runtime(BrowserKeyValueStore.layerLocalStorage);

export { runtime };
