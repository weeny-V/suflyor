import { useState } from "react";
import { useShallow } from "zustand/react/shallow";
import type { KeyProvider, SttProvider } from "../../lib/ws/protocol";
import { RadioGroup } from "../../ui/RadioGroup";
import { keyCheckText, providerNames, strings } from "../../ui/strings";
import { WaitButton } from "../../ui/WaitButton";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";

export function ProviderPicker({ value, onChange }: { value: SttProvider; onChange: (p: SttProvider) => void }) {
  const options = Object.entries(providerNames) as [SttProvider, string][];
  return <RadioGroup label={strings.sttProviderLabel} options={options} value={value} onChange={onChange} />;
}

type KeyText = { value: string; setValue: (v: string) => void; take: () => string };

/** The text of the key field. `take` hands it over and forgets it at once; a key typed for
 * one provider is forgotten when another one is chosen. */
export function useKeyInput(provider: KeyProvider): KeyText {
  const [value, setValue] = useState("");
  const [typedFor, setTypedFor] = useState(provider);
  if (typedFor !== provider) {
    setTypedFor(provider);
    setValue("");
  }
  return {
    value,
    setValue,
    take: () => {
      const taken = value;
      setValue("");
      return taken;
    },
  };
}

type KeyInputProps = { provider: KeyProvider; value: string; onChange: (v: string) => void };

export function KeyInput({ provider, value, onChange }: KeyInputProps) {
  return (
    <>
      <label className="key-field">
        {strings.sttKeyLabel}
        <input
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      </label>
      <p className="hint">{strings.sttKeyConsole(provider)}</p>
      <p className="hint">{strings.keyPasteHint}</p>
    </>
  );
}

/** What is known about the key of a provider and what is being done with it. */
export function useKey(provider: KeyProvider) {
  return useEngine(
    useShallow((s) => {
      const busy = (type: "keys.set" | "keys.check") =>
        s.pending.some(({ cmd }) => cmd.type === type && cmd.provider === provider);
      return {
        saved: s.keys[provider],
        saving: busy("keys.set"),
        checking: busy("keys.check"),
        result: s.keyCheck?.provider === provider ? s.keyCheck : null,
      };
    }),
  );
}

/** The key of a provider in the settings: save, check, delete. */
export function KeyForm({ provider, send }: { provider: KeyProvider; send: Send }) {
  const { saved, saving, checking, result } = useKey(provider);
  const clearKeyCheck = useEngine((s) => s.clearKeyCheck);
  const input = useKeyInput(provider);
  const busy = saving || checking;

  const set = (key: string) => {
    clearKeyCheck();
    void request(send, { type: "keys.set", provider, key });
  };
  const check = () => {
    clearKeyCheck();
    void request(send, { type: "keys.check", provider });
  };

  let status = "";
  if (saving) status = strings.keySaving;
  else if (checking) status = strings.keyChecking;
  else if (result) status = result.ok ? strings.sttKeyWorks : keyCheckText(result.code, provider);

  return (
    <>
      <p>{saved ? strings.sttKeySaved : strings.sttKeyMissing}</p>
      <KeyInput provider={provider} value={input.value} onChange={input.setValue} />
      <div className="row">
        <WaitButton waiting={busy} disabled={input.value.trim() === ""} onClick={() => set(input.take())}>
          {strings.sttKeySave}
        </WaitButton>
        <WaitButton waiting={busy} disabled={!saved} onClick={check}>
          {strings.sttKeyCheck}
        </WaitButton>
        <WaitButton waiting={busy} disabled={!saved} onClick={() => set("")}>
          {strings.sttKeyDelete}
        </WaitButton>
      </div>
      <div role="status" className={!busy && result && !result.ok ? "result error" : "result"}>
        {status}
      </div>
    </>
  );
}
