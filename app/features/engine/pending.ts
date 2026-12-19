import type { Command, ErrorCode, ErrorDetails, ErrorEvent, Event, Profile } from "../../lib/ws/protocol";

export type EngineError = { code: ErrorCode; details?: ErrorDetails };
/** Why a command of the main window failed. "noConnection": it did not reach the engine,
 * or the connection was lost before the answer. "noAnswer": the engine has kept silent. */
export type ActionError = EngineError | "noConnection" | "noAnswer";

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

/** Quitting now could lose what the command saves. Files are not meant: they have their own list. */
export function isSaving({ cmd }: Pending): boolean {
  return cmd.type !== "keys.check" && cmd.type !== "models.refresh" && cmd.type !== "profiles.add_file";
}

const CLAIMED_BY_COMMANDS = /^(PROFILE|FILE|SETTINGS|KEY|LLM)_/;

/** An `error` event about a command of the main window; the others are about the call. */
export function isActionError(code: ErrorCode, pending: Pending[]): boolean {
  return CLAIMED_BY_COMMANDS.test(code) || (code === "BAD_MESSAGE" && rejected(pending).length > 0);
}

/** The commands that a BAD_MESSAGE can be about. Settings and keys are answered before the
 * engine reads the next message, so one that is waiting is the one: a model that cannot be
 * used, say. Otherwise it is something with the user's own text in it, which may be too
 * long. The rest is left to wait for its own answer. */
export function rejected(pending: Pending[]): Pending[] {
  const inOrder = pending.find(({ cmd }) => cmd.type === "settings.set" || cmd.type === "keys.set");
  if (inOrder) return [inOrder];
  return pending.filter(({ cmd }) => cmd.type === "profiles.save" || cmd.type === "profiles.add_file");
}

function toError(e: ErrorEvent): EngineError {
  return e.details ? { code: e.code, details: e.details } : { code: e.code };
}

const DONE: Outcome = { ok: true };

type Save = Extract<Command, { type: "profiles.save" }>;

function hasFields(p: Profile, cmd: Save): boolean {
  return (
    p.name === cmd.name &&
    p.note === cmd.note &&
    p.mode === cmd.mode &&
    p.answer_model === cmd.answer_model &&
    p.names.join("\n") === cmd.names.join("\n")
  );
}

function canHaveMade({ cmd }: Pending, made: Profile): boolean {
  return cmd.type === "profiles.duplicate" || (cmd.type === "profiles.save" && cmd.id === null && hasFields(made, cmd));
}

/** Each new profile ends one command: the oldest that can have made it, since the engine
 * takes them in order. */
function created(pending: Pending[], before: Profile[], after: Profile[]): Ended[] {
  const ended: Ended[] = [];
  for (const made of after.filter((p) => !before.some((old) => old.id === p.id))) {
    const maker = pending.find((p) => canHaveMade(p, made) && !ended.some((x) => x.id === p.id));
    if (maker) ended.push({ id: maker.id, outcome: { ok: true, profileId: made.id } });
  }
  return ended;
}

/** A command on an existing profile has had its effect between the two lists. It is not
 * enough that a list came: one also comes when the engine has read the selected profile
 * after its start. */
function profileChange(cmd: Command, before: Profile[], after: Profile[], activeId: string | null): Outcome | null {
  const find = (list: Profile[], id: string) => list.find((p) => p.id === id);
  switch (cmd.type) {
    case "profiles.save": {
      const p = cmd.id === null ? undefined : find(after, cmd.id);
      return p && hasFields(p, cmd) ? DONE : null;
    }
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
      // without `changed` it only tells what is known about the keys
      return e.changed === undefined ? [] : first("keys.set", DONE);
    case "keys.checked":
      return pending
        .filter((p) => p.cmd.type === "keys.check" && p.cmd.provider === e.provider)
        .map((p) => ({ id: p.id, outcome: DONE }));
    case "models.state":
      return first("models.refresh", DONE);
    case "profiles.state":
      return [
        ...created(pending, before, e.items),
        ...pending.flatMap((p) => {
          const outcome = profileChange(p.cmd, before, e.items, e.active_id);
          return outcome ? [{ id: p.id, outcome }] : [];
        }),
      ];
    case "error": {
      if (!isActionError(e.code, pending)) return [];
      const failed: Outcome = { ok: false, error: toError(e) };
      if (e.details?.file !== undefined) return first("profiles.add_file", failed);
      if (e.code.startsWith("KEY_")) return first("keys.set", failed);
      if (e.code.startsWith("LLM_")) return first("models.refresh", failed);
      // two commands may end so, and the event does not tell which: none must wait for ever
      if (e.code.startsWith("SETTINGS_")) return [...first("settings.set", failed), ...first("profiles.select", failed)];
      if (e.code === "BAD_MESSAGE") return rejected(pending).map((p) => ({ id: p.id, outcome: failed }));
      const profileCommand = pending.find(
        (p) => p.cmd.type.startsWith("profiles.") && p.cmd.type !== "profiles.add_file",
      );
      return profileCommand ? [{ id: profileCommand.id, outcome: failed }] : [];
    }
    default:
      return [];
  }
}
