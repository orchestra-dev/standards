import { Context, Effect, Layer } from "effect";

const Greeting = Context.Service<string>("Greeting");

const greeted = Effect.map(Effect.service(Greeting), (text) => `${text}, Ada`);

const english = Layer.succeed(Greeting, "Hello");

export { english, greeted };
