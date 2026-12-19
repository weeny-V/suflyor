import type { ReactNode } from "react";
import "./ui.css";

type Props = {
  label: string;
  /** The id of the input. Without it the control names itself, like RadioGroup and Dropdown. */
  htmlFor?: string;
  children: ReactNode;
};

/** A field of a form: what it is about is above it. */
export function Field({ label, htmlFor, children }: Props) {
  return (
    <div className="field">
      {htmlFor ? <label htmlFor={htmlFor}>{label}</label> : <span className="label">{label}</span>}
      {children}
    </div>
  );
}
