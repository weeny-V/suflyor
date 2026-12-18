import { expectTypeOf, test } from "vitest";
import type { Command, Event } from "./protocol";

test("command union is discriminated", () => {
  expectTypeOf<Extract<Command, { type: "record.start" }>>().toHaveProperty("label");
  expectTypeOf<Extract<Event, { type: "audio.level" }>["db"]>().toEqualTypeOf<number>();
});
