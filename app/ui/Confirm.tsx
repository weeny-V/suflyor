import { useEffect, useRef } from "react";
import "./ui.css";

type Props = {
  question: string;
  yes: string;
  no: string;
  onConfirm: () => void;
  onCancel: () => void;
  /** The «yes» button is red: only for a question about deleting. */
  danger?: boolean;
};

/** A question inside the page; `confirm()` would open a window that a screen share shows.
 * After «no» the focus goes back to where it was; after «yes» it is up to the caller. */
export function Confirm({ question, yes, no, onConfirm, onCancel, danger = false }: Props) {
  const cancel = useRef<HTMLButtonElement>(null);
  const before = useRef<Element | null>(null);
  useEffect(() => {
    before.current = document.activeElement;
    cancel.current?.focus();
  }, []);
  const back = () => {
    if (before.current instanceof HTMLElement) before.current.focus();
    onCancel();
  };
  return (
    <div
      role="alertdialog"
      aria-label={question}
      className="confirm"
      onKeyDown={(e) => {
        if (e.key === "Escape") back();
      }}
    >
      <span>{question}</span>
      <div className="row">
        <button type="button" className={danger ? "danger" : undefined} onClick={onConfirm}>
          {yes}
        </button>
        <button type="button" ref={cancel} onClick={back}>
          {no}
        </button>
      </div>
    </div>
  );
}
