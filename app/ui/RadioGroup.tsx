import { useId } from "react";
import "./ui.css";

type Props<T extends string> = {
  label: string;
  /** Value and text, in the order shown. */
  options: [T, string][];
  value: T | null;
  onChange: (value: T) => void;
};

export function RadioGroup<T extends string>({ label, options, value, onChange }: Props<T>) {
  const name = useId();
  return (
    <div role="radiogroup" aria-label={label} className="radios">
      {options.map(([id, text]) => (
        <label key={id}>
          <input type="radio" name={name} checked={value === id} onChange={() => onChange(id)} />
          {text}
        </label>
      ))}
    </div>
  );
}
