import { strings } from "../../ui/strings";
import type { SkippedView } from "../engine/store";
import "./answers.css";

const MAX_NAME = 32;

/** The name comes from a model and may be long: the hint after it must stay in view. */
function shortName(name: string | null): string | null {
  return name && name.length > MAX_NAME ? `${name.slice(0, MAX_NAME - 1).trimEnd()}…` : name;
}

/** Why the last phrase got no answer, and how to get one anyway. */
export function SkipNote({ skipped }: { skipped: SkippedView | null }) {
  if (!skipped) return null;
  return <div className="skip-note">{strings.skipNote[skipped.reason](shortName(skipped.addressee))}</div>;
}
