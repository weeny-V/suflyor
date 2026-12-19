import { strings } from "../../ui/strings";
import type { SkippedView } from "../engine/store";
import "./answers.css";

/** Why the last phrase got no answer, and how to get one anyway. */
export function SkipNote({ skipped }: { skipped: SkippedView | null }) {
  if (!skipped) return null;
  return <div className="skip-note">{strings.skipNote[skipped.reason](skipped.addressee)}</div>;
}
