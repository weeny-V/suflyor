import type { Command } from "../../lib/ws/protocol";
import type { Outcome } from "./pending";
import { useEngine } from "./store";

export type Send = (cmd: Command) => boolean;

/** Far longer than any command takes. Only an answer that never comes takes so long:
 * nothing may wait for ever. */
export const LIMIT_MS = 120_000;

/** Sends a command and tells how it ended. Until then it is in `pending`; a failure is also
 * in `actionError`, except for a file: that one is shown next to the file. */
export function request(send: Send, cmd: Command): Promise<Outcome> {
  const { begin, giveUp } = useEngine.getState();
  const { id, outcome } = begin(cmd);
  const timer = setTimeout(() => giveUp(id, "noAnswer"), LIMIT_MS);
  void outcome.then(() => clearTimeout(timer));
  let sent = false;
  try {
    sent = send(cmd);
  } catch (e) {
    console.error(`${cmd.type} was not sent:`, e instanceof Error ? e.name : "");
  }
  if (!sent) giveUp(id, "noConnection");
  return outcome;
}
