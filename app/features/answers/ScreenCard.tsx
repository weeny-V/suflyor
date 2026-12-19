import { memo, useState } from "react";
import { BoldText } from "../../ui/BoldText";
import { errorText, strings } from "../../ui/strings";
import type { AnswerView } from "../engine/store";
import { Sources } from "./AnswerCard";
import { SpokenText } from "./SpokenText";
import "./screen-card.css";

/** The card of a task on the screen. The parts always stand in the same order — what to start
 * with, the result, the steps, the code, what to say — whatever order they are written in,
 * and every new part comes below what is already there: the text being read does not move.
 * The waiting text sits where the next part will be, so it takes nothing away from the start. */
export const ScreenCard = memo(function ScreenCard({ answer, autoOpen }: { answer: AnswerView; autoOpen: boolean }) {
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = choice ?? autoOpen;
  const { start, result, bullets, code_text, body, sources, state, code } = answer;
  const writing = state === "writing" || state === "slow";
  const resultLines = result ? result.split("\n") : [];
  const stepLines = bullets ? bullets.split("\n") : [];
  const solved = result || bullets || code_text || body;
  const waiting = writing && !start && !solved;
  const solving = writing && start !== "" && !solved;

  return (
    <article className={`card screen-card${open ? " open" : ""}${writing ? " writing" : ""}`}>
      <button type="button" className="question" aria-expanded={open} onClick={() => setChoice(!open)}>
        <span className="question-text">
          {strings.screenCardTitle}
          {!open && result && (
            <>
              {" "}
              — <BoldText text={resultLines[0]!} />
            </>
          )}
        </span>
      </button>
      {open && (
        <div className="answer">
          {start && (
            <section className="screen-part">
              <h3>{strings.screenStart}</h3>
              <SpokenText text={start} unfinished={writing && !solved} />
            </section>
          )}
          {waiting && <div className="waiting">{state === "slow" ? strings.answerSlow : strings.screenWaiting}</div>}
          {solving && <div className="waiting">{strings.screenSolving}</div>}
          {result && (
            <section className="screen-part">
              <h3>{strings.screenResult}</h3>
              <div className="screen-result">
                {resultLines.map((line, i) => (
                  <p key={i}>
                    <BoldText
                      text={line}
                      unfinished={writing && !bullets && !code_text && !body && i === resultLines.length - 1}
                    />
                  </p>
                ))}
              </div>
            </section>
          )}
          {stepLines.length > 0 && (
            <ol className="screen-steps">
              {stepLines.map((line, i) => (
                <li key={i}>
                  <BoldText text={line} unfinished={writing && !code_text && !body && i === stepLines.length - 1} />
                </li>
              ))}
            </ol>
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
              <SpokenText text={body} unfinished={writing} />
            </section>
          )}
          {state === "failed" && <div className="failed">{errorText[code ?? "LLM_FAILED"]({ onScreen: true })}</div>}
          <Sources sources={sources} />
        </div>
      )}
    </article>
  );
});
