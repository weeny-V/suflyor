import { strings } from "../../ui/strings";
import type { SkippedView } from "../engine/store";
import "./answers.css";

const MAX_NAME = 32;

/** The name comes from a model and may be long: the hint after it must stay in view. */
function shortName(name: string | null): string | null {
  return name && name.length > MAX_NAME ? `${name.slice(0, MAX_NAME - 1).trimEnd()}…` : name;
}

/** Why the last phrase got no answer, and how to get one anyway. `onlyMe`: the selected profile
 * answers only what is addressed to the user, so a real question may be skipped as "not_question". */
export function SkipNote({ skipped, onlyMe = false }: { skipped: SkippedView | null; onlyMe?: boolean }) {
  if (!skipped) return null;
  if (onlyMe && skipped.reason === "not_question") return <div className="skip-note">{strings.skipNoteOnlyMe}</div>;
  return <div className="skip-note">{strings.skipNote[skipped.reason](shortName(skipped.addressee))}</div>;
}
