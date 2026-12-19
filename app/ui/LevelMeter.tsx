import { strings } from "./strings";
import "./ui.css";

export function levelFraction(db: number): number {
  return Math.min(1, Math.max(0, (db + 60) / 60));
}

export function LevelMeter({ db }: { db: number }) {
  return (
    <div
      className="meter"
      role="meter"
      aria-label={strings.levelLabel}
      aria-valuemin={-60}
      aria-valuemax={0}
      aria-valuenow={Math.round(db)}
    >
      <div className="meter-fill" style={{ width: `${levelFraction(db) * 100}%` }} />
    </div>
  );
}
