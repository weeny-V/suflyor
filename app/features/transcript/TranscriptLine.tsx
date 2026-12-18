import type { Utterance } from "../engine/store";
import "./transcript.css";

/** Last finished utterances plus the unfinished tail (grey). Long text is cut from the top. */
export function TranscriptLine({ finals, partial }: { finals: Utterance[]; partial: string }) {
  if (finals.length === 0 && !partial) return null;
  return (
    <div className="transcript">
      {finals.map((u) => (
        <span key={u.id} className="final">
          {u.text}
        </span>
      ))}
      {partial ? <span className="pending">{partial}</span> : null}
    </div>
  );
}
