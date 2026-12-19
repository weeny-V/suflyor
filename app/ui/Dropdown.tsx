import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Icon } from "./Icon";
import "./ui.css";

export type Option = { value: string; label: string; hint?: string };
type Props = {
  /** For a screen reader; in sight it is the place around that says it. */
  label: string;
  options: Option[];
  value: string;
  onChange: (value: string) => void;
};

/** Instead of <select>, whose list is a window of its own and can be seen in a screen share.
 * This list opens inside the page. Nothing is chosen until Enter: each choice is sent on. */
export function Dropdown({ label, options, value, onChange }: Props) {
  const [active, setActive] = useState<number | null>(null); // null: closed
  const id = useId();
  const activeRef = useRef<HTMLDivElement>(null);
  const chosen = Math.max(
    0,
    options.findIndex((o) => o.value === value),
  );
  const open = active !== null;

  useEffect(() => {
    // a new Chromium returns a promise here, and React would take it for a cleanup function
    void activeRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [active]);

  const choose = (at: number) => {
    setActive(null);
    const picked = options[at];
    if (picked && picked.value !== value) onChange(picked.value);
  };

  const onKeyDown = (e: KeyboardEvent) => {
    const last = options.length - 1;
    if (active === null) {
      if (!["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) return;
      setActive(chosen);
    } else if (e.key === "ArrowDown") setActive(Math.min(last, active + 1));
    else if (e.key === "ArrowUp") setActive(Math.max(0, active - 1));
    else if (e.key === "Home") setActive(0);
    else if (e.key === "End") setActive(last);
    else if (e.key === "Enter" || e.key === " ") choose(active);
    else if (e.key === "Escape") setActive(null);
    else return;
    e.preventDefault();
  };

  return (
    <div className="dropdown">
      <button
        type="button"
        role="combobox"
        id={`${id}-button`}
        aria-label={label}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={`${id}-list`}
        aria-labelledby={`${id}-button ${id}-value`}
        aria-activedescendant={open ? `${id}-${active}` : undefined}
        onClick={() => setActive(open ? null : chosen)}
        onKeyDown={onKeyDown}
        onBlur={() => setActive(null)}
      >
        <span id={`${id}-value`}>{options[chosen]?.label}</span>
        <Icon name="chevron" />
      </button>
      {open ? (
        // the focus stays on the button, so a click in the list must not take it
        <div role="listbox" id={`${id}-list`} aria-label={label} onMouseDown={(e) => e.preventDefault()}>
          {options.map((o, i) => (
            <div
              key={o.value}
              ref={i === active ? activeRef : undefined}
              role="option"
              id={`${id}-${i}`}
              aria-selected={i === chosen}
              className={i === active ? "active" : undefined}
              onMouseMove={() => setActive(i)}
              onClick={() => choose(i)}
            >
              <span>{o.label}</span>
              {o.hint && <span className="hint">{o.hint}</span>}
            </div>
          ))}
        </div>
      ) : (
        options[chosen]?.hint && <span className="hint">{options[chosen].hint}</span>
      )}
    </div>
  );
}
