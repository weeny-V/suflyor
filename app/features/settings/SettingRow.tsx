import type { ReactNode } from "react";
import "./settings.css";

type Props = {
  label: string;
  hint?: string;
  /** The id of the input. Without it the control names itself, like RadioGroup and Dropdown. */
  htmlFor?: string;
  children: ReactNode;
};

/** A setting: what it is about on the left, what can be done on the right. */
export function SettingRow({ label, hint, htmlFor, children }: Props) {
  return (
    <div className="setting">
      <div>
        {htmlFor ? <label htmlFor={htmlFor}>{label}</label> : <span className="label">{label}</span>}
        {hint && <p className="hint">{hint}</p>}
      </div>
      <div className="control">{children}</div>
    </div>
  );
}
