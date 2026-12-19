import { memo, useState } from "react";
import type { AnswerSource } from "../../lib/ws/protocol";
import { BoldText } from "../../ui/BoldText";
import { Flag } from "../../ui/Flag";
import { Icon, type IconName } from "../../ui/Icon";
import { errorText, strings } from "../../ui/strings";
import type { AnswerView } from "../engine/store";
import { SpokenText } from "./SpokenText";

function Source({ icon, text }: { icon: IconName; text: string }) {
  return (
    <div className="source">
      <Icon name={icon} />
      <span>{text}</span>
    </div>
  );
}

export function Sources({ sources }: { sources: AnswerSource[] }) {
  const files = sources.flatMap((s) => (s.kind === "file" && s.name ? [s.name] : []));
  const has = (kind: AnswerSource["kind"]) => sources.some((s) => s.kind === kind);
  return (
    <>
      {files.length > 0 && <Source icon="file" text={strings.sourceFiles(files)} />}
      {has("general") && <Source icon="globe" text={strings.sourceGeneral} />}
      {has("template") && <Source icon="pen" text={strings.sourceTemplate} />}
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

  return (
    <article className={`card${open ? " open" : ""}${writing ? " writing" : ""}`}>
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
          {body && <SpokenText text={body} unfinished={writing} />}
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
