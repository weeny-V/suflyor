import { memo } from "react";
import { BoldText } from "../../ui/BoldText";
import { splitSentences } from "./sentences";

/** Memoized: a new piece re-reads only the line it belongs to. */
const Line = memo(function Line({ text, unfinished }: { text: string; unfinished: boolean }) {
  const sentences = splitSentences(text);
  return sentences.map((sentence, i) => (
    <p key={i}>
      <BoldText text={sentence} unfinished={unfinished && i === sentences.length - 1} />
    </p>
  ));
});

/** The words to read aloud, every sentence on a line of its own: after a glance at the other
 * person the eye finds its place again. `unfinished`: more text will follow. */
export function SpokenText({ text, unfinished }: { text: string; unfinished: boolean }) {
  const lines = text.split("\n");
  return (
    <div className="spoken">
      {lines.map((line, i) => (
        <Line key={i} text={line} unfinished={unfinished && i === lines.length - 1} />
      ))}
    </div>
  );
}
