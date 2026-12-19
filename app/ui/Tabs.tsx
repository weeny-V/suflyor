import { useRef, type KeyboardEvent, type ReactNode } from "react";
import "./ui.css";

export type Tab = { id: string; title: string; content: ReactNode };
type PanelsProps = {
  tabs: Tab[];
  chosen: string;
  /** The same for the list and its panels: they may stand far apart. */
  idPrefix: string;
};
type ListProps = PanelsProps & { label: string; onChoose: (id: string) => void };

const tabId = (prefix: string, id: string) => `${prefix}-tab-${id}`;
const panelId = (prefix: string, id: string) => `${prefix}-panel-${id}`;

/** The sections as stations of the line, one under another. */
export function TabList({ label, tabs, chosen, onChoose, idPrefix }: ListProps) {
  const buttons = useRef(new Map<string, HTMLButtonElement>());

  const choose = (id: string) => {
    if (id !== chosen) onChoose(id);
  };

  const onKeyDown = (e: KeyboardEvent) => {
    const at = tabs.findIndex((t) => t.id === chosen);
    const [next, previous] = [at + 1, at - 1];
    const target = {
      ArrowDown: next,
      ArrowRight: next,
      ArrowUp: previous,
      ArrowLeft: previous,
      Home: 0,
      End: tabs.length - 1,
    }[e.key];
    if (target === undefined) return;
    e.preventDefault();
    const { id } = tabs[(target + tabs.length) % tabs.length];
    choose(id);
    buttons.current.get(id)?.focus();
  };

  return (
    <div role="tablist" aria-label={label} aria-orientation="vertical" className="stations" onKeyDown={onKeyDown}>
      {tabs.map((t) => (
        <button
          key={t.id}
          ref={(el) => {
            if (el) buttons.current.set(t.id, el);
          }}
          type="button"
          role="tab"
          id={tabId(idPrefix, t.id)}
          aria-selected={t.id === chosen}
          aria-controls={panelId(idPrefix, t.id)}
          tabIndex={t.id === chosen ? 0 : -1}
          onClick={() => choose(t.id)}
        >
          {t.title}
        </button>
      ))}
    </div>
  );
}

/** Panels that are not shown stay in the page, so nothing typed in them is lost. */
export function TabPanels({ tabs, chosen, idPrefix }: PanelsProps) {
  return tabs.map((t) => (
    <div
      key={t.id}
      role="tabpanel"
      id={panelId(idPrefix, t.id)}
      aria-labelledby={tabId(idPrefix, t.id)}
      hidden={t.id !== chosen}
    >
      {t.content}
    </div>
  ));
}
