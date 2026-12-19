import { memo } from "react";

/** Text with **bold** parts. Nothing else is markup: the rest, HTML included, is shown as it is.
 *
 * The markers are never shown. A part that is not closed yet is bold to the end, so a word
 * does not change its width when the closing marker arrives. `unfinished`: more text will
 * follow, so a star at the very end may be half of a marker and waits for the next piece. */
export const BoldText = memo(function BoldText({ text, unfinished = false }: { text: string; unfinished?: boolean }) {
  const parts = text.split("**");
  const last = parts.length - 1;
  if (unfinished && parts[last].endsWith("*")) parts[last] = parts[last].slice(0, -1);
  return parts.map((part, i) => (i % 2 === 1 && part !== "" ? <strong key={i}>{part}</strong> : part));
});
