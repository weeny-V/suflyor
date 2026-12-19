import type { Command, ErrorCode, ErrorDetails, ErrorEvent, Event, Profile } from "../../lib/ws/protocol";

export type EngineError = { code: ErrorCode; details?: ErrorDetails };
/** Why a command of the main window failed. "noConnection": it did not reach the engine,
 * or the connection was lost before the answer. */
export type ActionError = EngineError | "noConnection";

/** A command that was sent and is not answered yet, without the secrets and the file in it. */
export type Pending = { id: number; cmd: Command };
/** `profileId`: the profile that the command has created. A key that was checked and does
 * not work is `ok` too: the check itself was done, its result is in `keyCheck`. */
export type Outcome = { ok: true; profileId?: string } | { ok: false; error: ActionError };
export type Ended = { id: number; outcome: Outcome };

export function withoutContent(cmd: Command): Command {
  if (cmd.type === "keys.set") return { ...cmd, key: "" };
  if (cmd.type === "profiles.add_file") return { ...cmd, data: "" };
  return cmd;
}

const CLAIMED_BY_COMMANDS = /^(PROFILE|FILE|SETTINGS|KEY|LLM)_/;

/** An `error` event about a command of the main window; the others are about the call. */
export function isActionError(code: ErrorCode, pending: Pending[]): boolean {
  return CLAIMED_BY_COMMANDS.test(code) || (code === "BAD_MESSAGE" && pending.length > 0);
}

function toError(e: ErrorEvent): EngineError {
  return e.details ? { code: e.code, details: e.details } : { code: e.code };
}

const DONE: Outcome = { ok: true };

/** The command has had its effect between the two lists. It is not enough that a list came:
 * one also comes when the engine has read the selected profile after its start. */
function profileChange(cmd: Command, before: Profile[], after: Profile[], activeId: string | null): Outcome | null {
  const find = (list: Profile[], id: string) => list.find((p) => p.id === id);
  switch (cmd.type) {
    case "profiles.save": {
      if (cmd.id === null) break;
      const p = find(after, cmd.id);
      const same =
        p?.name === cmd.name &&
        p.note === cmd.note &&
        p.mode === cmd.mode &&
        p.answer_model === cmd.answer_model &&
        p.names.join("\n") === cmd.names.join("\n");
      return same ? DONE : null;
    }
    case "profiles.duplicate":
      break;
    case "profiles.delete":
      return find(after, cmd.id) ? null : DONE;
    case "profiles.select":
      return activeId === cmd.id ? DONE : null;
    case "profiles.add_file": {
      const old = new Set(find(before, cmd.id)?.files.map((f) => f.id));
      return find(after, cmd.id)?.files.some((f) => f.name === cmd.name && !old.has(f.id)) ? DONE : null;
    }
    case "profiles.remove_file":
      return find(after, cmd.id)?.files.some((f) => f.id === cmd.file_id) ? null : DONE;
    default:
      return null;
  }
  const created = after.find((p) => !find(before, p.id));
  return created ? { ok: true, profileId: created.id } : null;
}

/** Which commands does this event answer? Commands have no numbers in the protocol, so an
 * answer is recognised by its kind, and commands on profiles by what has changed.
 * `before`: the profiles known until this event. */
export function answeredBy(pending: Pending[], e: Event, before: Profile[]): Ended[] {
  if (pending.length === 0) return [];
  // answers of one kind come in the order of the commands
  const first = (type: Command["type"], outcome: Outcome): Ended[] => {
    const found = pending.find((p) => p.cmd.type === type);
    return found ? [{ id: found.id, outcome }] : [];
  };
  switch (e.type) {
    case "settings.state":
      return first("settings.set", DONE);
    case "keys.state":
      return first("keys.set", DONE);
    case "keys.checked":
      return pending
        .filter((p) => p.cmd.type === "keys.check" && p.cmd.provider === e.provider)
        .map((p) => ({ id: p.id, outcome: DONE }));
    case "models.state":
      return first("models.refresh", DONE);
    case "profiles.state":
      return pending.flatMap((p) => {
        const outcome = profileChange(p.cmd, before, e.items, e.active_id);
        return outcome ? [{ id: p.id, outcome }] : [];
      });
    case "error": {
      if (!isActionError(e.code, pending)) return [];
      const failed: Outcome = { ok: false, error: toError(e) };
      if (e.details?.file !== undefined) return first("profiles.add_file", failed);
      if (e.code.startsWith("KEY_")) return first("keys.set", failed);
      if (e.code.startsWith("LLM_")) return first("models.refresh", failed);
      // two commands may end so, and the event does not tell which: none must wait for ever
      if (e.code.startsWith("SETTINGS_")) return [...first("settings.set", failed), ...first("profiles.select", failed)];
      // not understood, whichever it was
      if (e.code === "BAD_MESSAGE") return pending.map((p) => ({ id: p.id, outcome: failed }));
      const profileCommand = pending.find(
        (p) => p.cmd.type.startsWith("profiles.") && p.cmd.type !== "profiles.add_file",
      );
      return profileCommand ? [{ id: profileCommand.id, outcome: failed }] : [];
    }
    default:
      return [];
  }
}
