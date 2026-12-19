import type { Profile, ProfileMode, ProfilesSaveCommand } from "../../lib/ws/protocol";
import { strings } from "../../ui/strings";

/** What is in the fields of the editor; `names` as typed, separated by commas. */
export type Draft = { name: string; note: string; mode: ProfileMode; names: string; answerModel: string | null };
export type Problems = { name?: string; note?: string; names?: string };
type Fields = Omit<ProfilesSaveCommand, "type" | "id">;

// the limits of the protocol, in characters (an emoji is one)
export const MAX_NAME = 80;
const MAX_NOTE = 4000;
const MAX_NAMES = 10;
const MAX_NAMES_LENGTH = 40;

const length = (text: string) => [...text].length;
const fits = (name: string) => length(name) <= MAX_NAMES_LENGTH;

function parseNames(text: string): string[] {
  const names = text
    .toWellFormed()
    .split(",")
    .map((n) => n.trim());
  return [...new Set(names)].filter((n) => n !== "");
}

export function toDraft(p: Profile | null): Draft {
  if (p === null) return { name: "", note: "", mode: "all", names: "", answerModel: null };
  return { name: p.name, note: p.note, mode: p.mode, names: p.names.join(", "), answerModel: p.answer_model };
}

/** The fields of `profiles.save`. Names are used in the mode «Только мне» only: in the other
 * one those that the engine would refuse are left out, as nobody sees them. */
export function toFields(d: Draft): Fields {
  const names = parseNames(d.names);
  const sent = d.mode === "only_me" ? names : names.filter(fits).slice(0, MAX_NAMES);
  return {
    name: d.name.toWellFormed().trim(),
    note: d.note.toWellFormed(),
    mode: d.mode,
    names: sent as Fields["names"], // the generated type is a union of tuples of 0 to 10 strings
    answer_model: d.answerModel,
  };
}

export function sameFields(a: Draft, b: Draft): boolean {
  return JSON.stringify(toFields(a)) === JSON.stringify(toFields(b));
}

export function findProblems(d: Draft): Problems {
  const problems: Problems = {};
  if (d.name.trim() === "") problems.name = strings.profileNameMissing;
  if (length(d.note) > MAX_NOTE) problems.note = strings.profileNoteTooLong(length(d.note));
  if (d.mode === "only_me") {
    const names = parseNames(d.names);
    if (names.length === 0) problems.names = strings.profileNamesMissing;
    else if (names.length > MAX_NAMES || !names.every(fits)) problems.names = strings.profileNamesTooMany;
  }
  return problems;
}
