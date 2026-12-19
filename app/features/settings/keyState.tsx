import { useEffect, useState } from "react";
import { useShallow } from "zustand/react/shallow";
import type { KeyProvider } from "../../lib/ws/protocol";
import type { KeyState } from "../../ui/strings";
import { useEngine } from "../engine/store";
import "./settings.css";

/** What is known about the key of a provider, also from before a restart. */
export function useKeyState(provider: KeyProvider): KeyState {
  return useEngine(
    useShallow((s): KeyState => {
      if (!s.keys[provider]) return { state: "none" };
      const verdict = s.keyVerdicts[provider];
      return verdict ? { state: verdict.ok ? "works" : "refused", at: verdict.at } : { state: "unchecked" };
    }),
  );
}

/** Only next to words that say the same. */
export function KeyDot({ state }: { state: KeyState["state"] }) {
  return <span className={`key-dot ${state}`} aria-hidden="true" />;
}

/** The window may stay open for days, and «сегодня» must not outlive the day. */
export function useToday(): Date {
  const [today, setToday] = useState(() => new Date().toDateString());
  useEffect(() => {
    const timer = setInterval(() => setToday(new Date().toDateString()), 60_000);
    return () => clearInterval(timer);
  }, []);
  return new Date(today);
}
