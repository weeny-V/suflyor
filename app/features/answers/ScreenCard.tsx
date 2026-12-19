import { memo, useState } from "react";
import { BoldText } from "../../ui/BoldText";
import { errorText, strings } from "../../ui/strings";
import type { AnswerView } from "../engine/store";
import { Sources } from "./AnswerCard";
import "./screen-card.css";

/** A paragraph to a line. `unfinished`: the last one is still being written. */
function Lines({ text, className, unfinished }: { text: string; className?: string; unfinished: boolean }) {
  const lines = text.split("\n");
  return (
    <div className={className}>
      {lines.map((line, i) => (
        <p key={i}>
          <BoldText text={line} unfinished={unfinished && i === lines.length - 1} />
        </p>
      ))}
    </div>
  );
}

/** The card of a task on the screen. The parts always stand in the same order — what to start
 * with, the result, the steps, the code, what to say — whatever order they are written in,
 * and every new part comes below what is already there: the text being read does not move.
 * The waiting text sits where the next part will be, so it takes nothing away from the start. */
export const ScreenCard = memo(function ScreenCard({ answer, autoOpen }: { answer: AnswerView; autoOpen: boolean }) {
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = choice ?? autoOpen;
  const { start, result, bullets, code_text, body, sources, state, code } = answer;
  const writing = state === "writing" || state === "slow";
  const stepLines = bullets ? bullets.split("\n") : [];
  const solved = result || bullets || code_text || body;
  const waiting = writing && !start && !solved;
  const solving = writing && start !== "" && !solved;

  return (
    <article className="card screen-card">
      <button type="button" className="question" aria-expanded={open} onClick={() => setChoice(!open)}>
        <span className="question-text">
          <span className="screen-title">{strings.screenCardTitle}</span>
          {!open && result && (
            <span className="screen-peek">
              {" "}
              — <BoldText text={result.split("\n")[0]!} />
            </span>
          )}
        </span>
      </button>
      {open && (
        <div className="answer">
          {start && (
            <section className="screen-part">
              <h3>{strings.screenStart}</h3>
              <Lines text={start} unfinished={writing && !solved} />
            </section>
          )}
          {waiting && <div className="waiting">{state === "slow" ? strings.answerSlow : strings.screenWaiting}</div>}
          {solving && <div className="waiting">{strings.screenSolving}</div>}
          {result && (
            <section className="screen-part">
              <h3>{strings.screenResult}</h3>
              <Lines text={result} className="screen-result" unfinished={writing && !bullets && !code_text && !body} />
            </section>
          )}
          {stepLines.length > 0 && (
            <ul className="screen-steps">
              {stepLines.map((line, i) => (
                <li key={i}>
                  <BoldText text={line} unfinished={writing && !code_text && !body && i === stepLines.length - 1} />
                </li>
              ))}
            </ul>
          )}
          {/* exactly as it came: not through BoldText, nothing trimmed */}
          {code_text && (
            <pre className="screen-code">
              <code>{code_text}</code>
            </pre>
          )}
          {body && (
            <section className="screen-part">
              <h3>{strings.screenSpoken}</h3>
              <Lines text={body} className="spoken" unfinished={writing} />
            </section>
          )}
          {state === "failed" && <div className="failed">{errorText[code ?? "LLM_FAILED"]({ onScreen: true })}</div>}
          <Sources sources={sources} />
        </div>
      )}
    </article>
  );
});
