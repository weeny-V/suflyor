import { memo, useState, type ReactNode } from "react";
import { BoldText } from "../../ui/BoldText";
import { Icon } from "../../ui/Icon";
import { errorText, strings } from "../../ui/strings";
import type { AnswerView } from "../engine/store";
import { Sources } from "./AnswerCard";
import { SpokenText } from "./SpokenText";
import "./screen-card.css";

/** `title` null: the text alone. */
function Part({ title, children }: { title: string | null; children: ReactNode }) {
  return (
    <section className="screen-part">
      {title !== null && <h3>{title}</h3>}
      {children}
    </section>
  );
}

/** `unfinished`: more text will follow. */
function Result({ text, unfinished }: { text: string; unfinished: boolean }) {
  const lines = text.split("\n");
  return (
    <div className="screen-result">
      {lines.map((line, i) => (
        <p key={i}>
          <BoldText text={line} unfinished={unfinished && i === lines.length - 1} />
        </p>
      ))}
    </div>
  );
}

/** What came of looking at a quick answer again: a line under it, or the right answer. */
function Check({ answer }: { answer: AnswerView }) {
  switch (answer.check) {
    case null:
      return null;
    case "corrected":
      return (
        <Part title={strings.screenFix}>
          <Result text={answer.fix_result} unfinished={false} />
          {answer.fix_why && <SpokenText text={answer.fix_why} unfinished={false} />}
        </Part>
      );
    case "checking":
      return <div className="source">{strings.screenChecking}</div>;
    case "failed":
      return <div className="source">{strings.screenCheckFailed}</div>;
    case "confirmed":
      return (
        <div className="source">
          <Icon name="check" />
          <span>{strings.screenConfirmed}</span>
        </div>
      );
  }
}

/** The card of a task on the screen. The parts always stand in the same order — what to start
 * with, the result, the steps, the code, what to say — whatever order they are written in,
 * and every new part comes below what is already there: the text being read does not move.
 * The waiting text sits where the next part will be, so it takes nothing away from the start.
 * Without a start the answer comes first and nothing needs a heading: the result says it all. */
export const ScreenCard = memo(function ScreenCard({ answer, autoOpen }: { answer: AnswerView; autoOpen: boolean }) {
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = choice ?? autoOpen;
  const { start, result, bullets, code_text, body, sources, state, code, check } = answer;
  const writing = state === "writing" || state === "slow";
  const growing = writing && check === null; // an answer that is being checked is whole
  const stepLines = bullets ? bullets.split("\n") : [];
  const solved = result || bullets || code_text || body;
  const waiting = writing && !start && !solved;
  const solving = writing && start !== "" && !solved;
  const peek = (answer.fix_result || result).split("\n")[0];
  // struck through it stays where it is, and a screen reader can tell that it is wrong
  const Answer = check === "corrected" ? "del" : "div";

  return (
    <article className={`card screen-card${open ? " open" : ""}${writing ? " writing" : ""}`}>
      <button type="button" className="question" aria-expanded={open} onClick={() => setChoice(!open)}>
        <span className="question-text">
          {strings.screenCardTitle}
          {!open && peek && (
            <>
              {" "}
              — <BoldText text={peek} />
            </>
          )}
        </span>
      </button>
      {open && (
        <div className="answer">
          {start && (
            <Part title={strings.screenStart}>
              <SpokenText text={start} unfinished={writing && !solved} />
            </Part>
          )}
          {waiting && <div className="waiting">{state === "slow" ? strings.answerSlow : strings.screenWaiting}</div>}
          {solving && <div className="waiting">{strings.screenSolving}</div>}
          {solved && (
            <Answer className="screen-answer">
              {result && (
                <Part title={start ? strings.screenResult : null}>
                  <Result text={result} unfinished={growing && !bullets && !code_text && !body} />
                </Part>
              )}
              {stepLines.length > 0 && (
                <ol className="screen-steps">
                  {stepLines.map((line, i) => (
                    <li key={i}>
                      <BoldText text={line} unfinished={growing && !code_text && !body && i === stepLines.length - 1} />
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
                <Part title={start ? strings.screenSpoken : null}>
                  <SpokenText text={body} unfinished={growing} />
                </Part>
              )}
            </Answer>
          )}
          <Check answer={answer} />
          {state === "failed" && <div className="failed">{errorText[code ?? "LLM_FAILED"]({ onScreen: true })}</div>}
          <Sources sources={sources} />
        </div>
      )}
    </article>
  );
});
