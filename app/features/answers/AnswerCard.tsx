import { memo, useState } from "react";
import type { AnswerSource } from "../../lib/ws/protocol";
import { BoldText } from "../../ui/BoldText";
import { Flag } from "../../ui/Flag";
import { errorText, strings } from "../../ui/strings";
import type { AnswerView } from "../engine/store";

export function Sources({ sources }: { sources: AnswerSource[] }) {
  const files = sources.flatMap((s) => (s.kind === "file" && s.name ? [s.name] : []));
  const has = (kind: AnswerSource["kind"]) => sources.some((s) => s.kind === kind);
  return (
    <>
      {files.length > 0 && <div className="source">{strings.sourceFiles(files)}</div>}
      {has("general") && <div className="source">{strings.sourceGeneral}</div>}
      {has("template") && <div className="source">{strings.sourceTemplate}</div>}
    </>
  );
}

/** `autoOpen` decides until the user clicks the question; then their choice stays for as
 * long as the card exists (a reconnect keeps it: the card has the same id). */
export const AnswerCard = memo(function AnswerCard({ answer, autoOpen }: { answer: AnswerView; autoOpen: boolean }) {
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = choice ?? autoOpen;
  const { question, lang, bullets, body, sources, state, code } = answer;
  const writing = state === "writing" || state === "slow";
  // every line is its own memoized text: a new piece re-reads only the line it belongs to
  const bulletLines = bullets ? bullets.split("\n") : [];
  const bodyLines = body ? body.split("\n") : [];

  return (
    <article className="card">
      <button type="button" className="question" aria-expanded={open} onClick={() => setChoice(!open)}>
        <span className="question-text">«{question}»</span>
        {lang !== "other" && <Flag lang={lang} />}
      </button>
      {open && (
        <div className="answer">
          {bulletLines.length > 0 && (
            <ul>
              {bulletLines.map((line, i) => (
                <li key={i}>
                  <BoldText text={line} unfinished={writing && !body && i === bulletLines.length - 1} />
                </li>
              ))}
            </ul>
          )}
          {bodyLines.length > 0 && (
            <div className="spoken">
              {bodyLines.map((line, i) => (
                <p key={i}>
                  <BoldText text={line} unfinished={writing && i === bodyLines.length - 1} />
                </p>
              ))}
            </div>
          )}
          {writing && !bullets && !body && (
            <div className="waiting">{state === "slow" ? strings.answerSlow : strings.answerWriting}</div>
          )}
          {state === "failed" && <div className="failed">{errorText[code ?? "LLM_FAILED"]()}</div>}
          <Sources sources={sources} />
        </div>
      )}
    </article>
  );
});
