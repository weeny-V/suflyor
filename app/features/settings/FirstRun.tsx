import { useEffect, useRef, useState } from "react";
import type { Command } from "../../lib/ws/protocol";
import { LevelMeter } from "../../ui/LevelMeter";
import { errorText, strings } from "../../ui/strings";
import { useEngine } from "../engine/store";
import { KeyInput, ProviderPicker, useKeyInput } from "./KeyField";
import "./settings.css";

type Props = {
  send: (cmd: Command) => boolean;
  onDone: () => void;
  /** Called when the user submits a key: from then on the wizard must outlive `keys.state`. */
  onPin?: () => void;
};

export function FirstRun({ send, onDone, onPin }: Props) {
  const { settings, keys, keyCheck, audio, clearKeyCheck } = useEngine();
  const provider = settings.sttProvider;
  const input = useKeyInput();
  const [step, setStep] = useState<1 | 2>(1);
  const [submitted, setSubmitted] = useState(false);
  const startedHere = useRef(false);
  const result = keyCheck && keyCheck.provider === provider ? keyCheck : null;

  const failed = submitted && result !== null && !result.ok;

  // only a result that answers a check made in this wizard moves on
  useEffect(() => {
    if (submitted && result?.ok) setStep(2);
  }, [submitted, result]);

  const check = () => {
    onPin?.();
    clearKeyCheck();
    setSubmitted(true);
    // an empty field with a key already saved is a retry: only the check goes out
    if (input.value !== "") send({ type: "keys.set", provider, key: input.take() });
    send({ type: "keys.check", provider });
  };

  const remove = () => {
    clearKeyCheck();
    send({ type: "keys.set", provider, key: "" });
  };

  const listen = () => {
    startedHere.current = true;
    send({ type: "audio.start" });
  };

  const done = () => {
    if (startedHere.current) send({ type: "audio.stop" });
    onDone();
  };

  if (step === 2) {
    return (
      <section className="stt wizard">
        <h2>{strings.wizardStep2}</h2>
        <p className="hint">{strings.wizardStep2Hint}</p>
        <LevelMeter db={audio.db} />
        <div className="row">
          {!audio.running && (
            <button type="button" onClick={listen}>
              {strings.listen}
            </button>
          )}
          <button type="button" onClick={done}>
            {strings.wizardDone}
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className="stt wizard">
      <h2>{strings.wizardTitle}</h2>
      <ProviderPicker value={provider} onChange={(p) => send({ type: "settings.set", stt_provider: p })} />
      <KeyInput value={input.value} onChange={input.setValue} />
      <p className="hint">{strings.sttKeyConsole(provider)}</p>
      <div className="row">
        <button type="button" disabled={input.value.trim() === "" && !keys[provider]} onClick={check}>
          {strings.wizardCheck}
        </button>
        {failed && keys[provider] && (
          <button type="button" onClick={remove}>
            {strings.sttKeyDelete}
          </button>
        )}
      </div>
      <div role="status" className="result error">
        {failed && result ? errorText[result.code ?? "STT_FAILED"]({ provider }) : ""}
      </div>
    </section>
  );
}
