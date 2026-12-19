import { levelFraction } from "./LevelMeter";
import { strings } from "./strings";
import "./ui.css";

const BARS = 5;

/** The small level meter of the overlay strip: five bars, as many lit as the sound is loud. */
export function LevelBars({ db }: { db: number }) {
  const lit = Math.round(levelFraction(db) * BARS);
  return (
    <span
      className="level-bars"
      role="meter"
      aria-label={strings.levelLabel}
      aria-valuemin={-60}
      aria-valuemax={0}
      aria-valuenow={Math.round(db)}
    >
      {Array.from({ length: BARS }, (_, i) => (
        <i key={i} className={i < lit ? "on" : undefined} style={{ height: 6 + i * 2 }} />
      ))}
    </span>
  );
}
