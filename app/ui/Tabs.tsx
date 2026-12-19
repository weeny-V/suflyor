import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import "./ui.css";

type Tab = { id: string; title: string; content: ReactNode };
type Props = { label: string; tabs: Tab[]; initial: string; onChange?: () => void };

/** Panels that are not shown stay in the page, so nothing typed in them is lost. */
export function Tabs({ label, tabs, initial, onChange }: Props) {
  const [chosen, setChosen] = useState(initial);
  const prefix = useId();
  const buttons = useRef(new Map<string, HTMLButtonElement>());

  const choose = (id: string) => {
    if (id === chosen) return;
    setChosen(id);
    onChange?.();
  };

  const onKeyDown = (e: KeyboardEvent) => {
    const at = tabs.findIndex((t) => t.id === chosen);
    const target = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: tabs.length - 1 }[e.key];
    if (target === undefined) return;
    e.preventDefault();
    const { id } = tabs[(target + tabs.length) % tabs.length];
    choose(id);
    buttons.current.get(id)?.focus();
  };

  return (
    <>
      <div role="tablist" aria-label={label} className="tabs" onKeyDown={onKeyDown}>
        {tabs.map((t) => (
          <button
            key={t.id}
            ref={(el) => {
              if (el) buttons.current.set(t.id, el);
            }}
            type="button"
            role="tab"
            id={`${prefix}-tab-${t.id}`}
            aria-selected={t.id === chosen}
            aria-controls={`${prefix}-panel-${t.id}`}
            tabIndex={t.id === chosen ? 0 : -1}
            onClick={() => choose(t.id)}
          >
            {t.title}
          </button>
        ))}
      </div>
      {tabs.map((t) => (
        <div
          key={t.id}
          role="tabpanel"
          id={`${prefix}-panel-${t.id}`}
          aria-labelledby={`${prefix}-tab-${t.id}`}
          hidden={t.id !== chosen}
        >
          {t.content}
        </div>
      ))}
    </>
  );
}
