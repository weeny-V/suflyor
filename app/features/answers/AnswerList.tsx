import { memo, useState } from "react";
import { strings } from "../../ui/strings";
import { useEngine, type AnswerView } from "../engine/store";
import { AnswerCard } from "./AnswerCard";
import "./answers.css";

/** The newest card is open, the older ones are closed. While the user has scrolled away
 * from the top, nothing closes: the cards that were open then, and those that came since,
 * stay open until the top is reached again. The browser keeps the text in place when
 * something is added above it (scroll anchoring; it works only below the very top). */
function Cards({ answers }: { answers: AnswerView[] }) {
  /** The newest card at the moment the user left the top; null at the top. */
  const [awayFrom, setAwayFrom] = useState<number | null>(null);
  return (
    <section
      className="answers"
      aria-label={strings.answersLabel}
      onScroll={(e) => {
        const away = e.currentTarget.scrollTop > 0;
        setAwayFrom((from) => (away ? (from ?? answers[0].id) : null));
      }}
    >
      {answers.map((a, i) => (
        <AnswerCard key={a.id} answer={a} autoOpen={i === 0 || (awayFrom !== null && a.id >= awayFrom)} />
      ))}
    </section>
  );
}

export const AnswerList = memo(function AnswerList() {
  const answers = useEngine((s) => s.answers);
  // an empty list is unmounted, so a new session or a new engine starts at the top
  return answers.length > 0 ? <Cards answers={answers} /> : null;
});
