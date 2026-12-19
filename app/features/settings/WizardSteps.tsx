import { strings } from "../../ui/strings";
import "../../ui/ui.css";

export type WizardStep = "stt" | "sound" | "claude" | "profile";

const order: WizardStep[] = ["stt", "sound", "claude", "profile"];

/** Where the user is in the first-run wizard. A step that was not needed counts as done. */
export function WizardSteps({ step }: { step: WizardStep }) {
  const at = order.indexOf(step);
  return (
    <ol aria-label={strings.wizardStepsLabel} className="stations">
      {order.map((s, i) => (
        <li key={s} aria-current={s === step ? "step" : undefined} className={i < at ? "done" : undefined}>
          {strings.wizardSteps[s]}
        </li>
      ))}
    </ol>
  );
}
