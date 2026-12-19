import type { Send } from "../engine/request";
import { isListening, useEngine } from "../engine/store";

// Outside the component: the engine may have to be told after the step has gone.
/** The wizard has turned listening on, and nobody has turned it off since. */
let mine = false;
/** It is to be turned off, but the engine could not be told. */
let owed: Send | null = null;

export function startListening(send: Send): boolean {
  owed = null;
  mine = send({ type: "audio.start" });
  return mine;
}

/** Turns off what the wizard has turned on. Listening that the user has turned on in
 * another way is left alone. */
export function stopListening(send: Send): void {
  if (!mine) return;
  mine = false;
  if (!send({ type: "audio.stop" })) owed = send;
}

useEngine.subscribe((now, before) => {
  // turned off by somebody else: if it comes on again, it is theirs
  if (isListening(before) && !isListening(now)) mine = false;
  // a new engine does not listen until the user tells it to
  if (now.engine === "restarting") {
    mine = false;
    owed = null;
  }
  // The engine is back and tells what it does: first the sound, then the streams, then the
  // settings. Once that is known, it is up to the user.
  if (!owed || now.conn !== "open") return;
  const soundIsOn = now.audio !== before.audio && now.audio.running;
  if (!soundIsOn && now.settings === before.settings) return;
  const send = owed;
  owed = null;
  if (isListening(now) && !send({ type: "audio.stop" })) owed = send;
});
