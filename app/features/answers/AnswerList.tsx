import { memo, useLayoutEffect, useRef } from "react";
import { strings } from "../../ui/strings";
import { useEngine, type AnswerView } from "../engine/store";
import { AnswerCard } from "./AnswerCard";
import { ScreenCard } from "./ScreenCard";
import "./answers.css";

/** The newest card is open, the older ones are closed. A new answer is in view at once, also
 * when the user has scrolled down: in a call the question just asked is the one that counts.
 * While text comes to a card, the browser's scroll anchoring keeps the text being read in place
 * (not at the very top of the list): do not turn `overflow-anchor` off. */
function Cards({ answers }: { answers: AnswerView[] }) {
  const list = useRef<HTMLElement>(null);
  const newest = answers[0].id;
  useLayoutEffect(() => {
    if (list.current) list.current.scrollTop = 0;
  }, [newest]);
  return (
    <section ref={list} className="answers" aria-label={strings.answersLabel}>
      {answers.map((a, i) =>
        a.kind === "screen" ? (
          <ScreenCard key={a.id} answer={a} autoOpen={i === 0} />
        ) : (
          <AnswerCard key={a.id} answer={a} autoOpen={i === 0} />
        ),
      )}
    </section>
  );
}

export const AnswerList = memo(function AnswerList() {
  const answers = useEngine((s) => s.answers);
  // an empty list is unmounted, so a new session or a new engine starts at the top
  return answers.length > 0 ? <Cards answers={answers} /> : null;
});
