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

/** `unfinished`: more text will follow. `wrong`: the numbers of the lines to strike through. */
function Result({ text, unfinished, wrong = [] }: { text: string; unfinished: boolean; wrong?: number[] }) {
  const lines = text.split("\n");
  return (
    <div className="screen-result">
      {lines.map((line, i) => {
        const shown = <BoldText text={line} unfinished={unfinished && i === lines.length - 1} />;
        return <p key={i}>{wrong.includes(i) ? <del>{shown}</del> : shown}</p>;
      })}
    </div>
  );
}

/** What a correction has changed: the numbers of the wrong lines of the result, and the right
 * lines. The engine keeps the order and the wording of the lines that were right; fewer lines are
 * the whole answer, without those that were too much. */
function changes({ check, result, fix_result }: AnswerView): { wrong: number[]; right: string[] } {
  if (check !== "corrected") return { wrong: [], right: [] };
  const was = result.split("\n").map((line) => line.trim());
  const now = fix_result.split("\n").map((line) => line.trim());
  if (now.length < was.length) {
    return { wrong: was.flatMap((line, i) => (now.includes(line) ? [] : [i])), right: now };
  }
  const right = now.filter((line, i) => line !== was[i]);
  return {
    wrong: was.flatMap((line, i) => (line === now[i] ? [] : [i])),
    right: right.length > 0 ? right : now,
  };
}

/** What came of looking at a quick answer again: a line under it, or the `right` answers. */
function Check({ answer, right }: { answer: AnswerView; right: string[] }) {
  switch (answer.check) {
    case null:
      return null;
    case "corrected":
      return (
        <Part title={strings.screenFix}>
          <Result text={right.join("\n")} unfinished={false} />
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
  const { wrong, right } = changes(answer);
  const peek = right.length > 0 ? strings.screenCardFixed(right[0]!) : result.split("\n")[0];
  // struck through it stays where it is, and a screen reader can tell that it is wrong
  const allWrong = check === "corrected" && wrong.length === result.split("\n").length;
  const Answer = allWrong ? "del" : "div";
  const Why = wrong.length > 0 && !allWrong ? "del" : "div";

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
                  <Result
                    text={result}
                    unfinished={growing && !bullets && !code_text && !body}
                    wrong={allWrong ? [] : wrong}
                  />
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
                  <Why>
                    <SpokenText text={body} unfinished={growing} />
                  </Why>
                </Part>
              )}
            </Answer>
          )}
          <Check answer={answer} right={right} />
          {state === "failed" && <div className="failed">{errorText[code ?? "LLM_FAILED"]({ onScreen: true })}</div>}
          <Sources sources={sources} />
        </div>
      )}
    </article>
  );
});
