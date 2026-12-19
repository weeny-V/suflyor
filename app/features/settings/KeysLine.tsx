import type { KeyState } from "../../ui/strings";
import { keyStateShort, strings } from "../../ui/strings";
import { KeyDot, useKeyState } from "./keyState";
import { useWantedSettings } from "./useWantedSettings";
import "./settings.css";

/** What is known about the keys in use: of the chosen recognition service and of Claude. */
export function KeysLine({ onOpen }: { onOpen: () => void }) {
  const { sttProvider } = useWantedSettings();
  const stt = useKeyState(sttProvider);
  const answers = useKeyState("anthropic");
  const entry = (name: string, { state }: KeyState) => (
    <button type="button" aria-label={`${name}: ${keyStateShort[state]}`} onClick={onOpen}>
      <KeyDot state={state} />
      <span>
        {name}
        <span className="state">{keyStateShort[state]}</span>
      </span>
    </button>
  );
  return (
    <div role="group" aria-label={strings.keysLine} className="keys-line">
      {entry(strings.keysLineStt(sttProvider), stt)}
      {entry(strings.keysLineAnswers, answers)}
    </div>
  );
}
