import type { Command } from "../../lib/ws/protocol";
import { errorText, strings } from "../../ui/strings";
import { useEngine } from "../engine/store";
import { KeyInput, ProviderPicker, useKeyInput } from "./KeyField";
import "./settings.css";

export function SttSettings({ send }: { send: (cmd: Command) => boolean }) {
  const { keys, settings, keyCheck, clearKeyCheck } = useEngine();
  const provider = settings.sttProvider;
  const hasKey = keys[provider];
  const input = useKeyInput();
  const result = keyCheck && keyCheck.provider === provider ? keyCheck : null;

  const save = () => {
    clearKeyCheck();
    send({ type: "keys.set", provider, key: input.take() });
  };
  const check = () => {
    clearKeyCheck();
    send({ type: "keys.check", provider });
  };
  const remove = () => {
    clearKeyCheck();
    send({ type: "keys.set", provider, key: "" });
  };

  return (
    <section className="stt">
      <h2>{strings.sttTitle}</h2>
      <ProviderPicker value={provider} onChange={(p) => send({ type: "settings.set", stt_provider: p })} />
      <p>{hasKey ? strings.sttKeySaved : strings.sttKeyMissing}</p>
      <KeyInput value={input.value} onChange={input.setValue} />
      <p className="hint">{strings.sttKeyConsole(provider)}</p>
      <div className="row">
        <button type="button" disabled={input.value.trim() === ""} onClick={save}>
          {strings.sttKeySave}
        </button>
        <button type="button" disabled={!hasKey} onClick={check}>
          {strings.sttKeyCheck}
        </button>
        <button type="button" disabled={!hasKey} onClick={remove}>
          {strings.sttKeyDelete}
        </button>
      </div>
      <div role="status" className={result && !result.ok ? "result error" : "result"}>
        {result ? (result.ok ? strings.sttKeyWorks : errorText[result.code ?? "STT_FAILED"]({ provider })) : ""}
      </div>
    </section>
  );
}
