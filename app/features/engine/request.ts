import type { Command } from "../../lib/ws/protocol";
import type { Outcome } from "./pending";
import { useEngine } from "./store";

export type Send = (cmd: Command) => boolean;

/** Sends a command and tells how it ended. Until then it is in `pending`; a failure is also
 * in `actionError`, except for a file: that one is shown next to the file. */
export function request(send: Send, cmd: Command): Promise<Outcome> {
  const { begin, notSent } = useEngine.getState();
  const { id, outcome } = begin(cmd);
  if (!send(cmd)) notSent(id);
  return outcome;
}
