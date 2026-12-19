import { useId, useState } from "react";
import { useShallow } from "zustand/react/shallow";
import type { KeyProvider, SttProvider } from "../../lib/ws/protocol";
import { RadioGroup } from "../../ui/RadioGroup";
import { keyCheckText, keyStateText, providerNames, refusedKeyHint, strings } from "../../ui/strings";
import { WaitButton } from "../../ui/WaitButton";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";
import { KeyDot, useKeyState, useToday } from "./keyState";
import { SettingRow } from "./SettingRow";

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

type KeyInputProps = { id: string; saved: boolean; value: string; onChange: (v: string) => void };

/** The field alone: its label and where to get the key are up to the place it stands in. */
export function KeyInput({ id, saved, value, onChange }: KeyInputProps) {
  return (
    <input
      id={id}
      type="password"
      autoComplete="off"
      spellCheck={false}
      placeholder={saved ? strings.keyHidden : undefined}
      value={value}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

export function KeyHint({ saved }: { saved: boolean }) {
  return (
    <p className="hint">
      {saved && <span>{strings.keyHiddenHint} </span>}
      <span>{strings.keyPasteHint}</span>
    </p>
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

/** The key of a provider in the settings: save (and check), check, delete. What is known
 * about the key stays in sight; the line under it is for what is under way and what to do. */
export function KeyForm({ provider, send }: { provider: KeyProvider; send: Send }) {
  const { saved, saving, checking, result } = useKey(provider);
  const state = useKeyState(provider);
  const today = useToday();
  const clearKeyCheck = useEngine((s) => s.clearKeyCheck);
  const input = useKeyInput(provider);
  const inputId = useId();
  const busy = saving || checking;

  const check = () => {
    clearKeyCheck();
    void request(send, { type: "keys.check", provider });
  };
  const save = async () => {
    clearKeyCheck();
    const saving = await request(send, { type: "keys.set", provider, key: input.take() });
    if (saving.ok) check(); // if it has failed, that would check the old key
  };
  const remove = () => {
    clearKeyCheck();
    void request(send, { type: "keys.set", provider, key: "" });
  };

  const refused = state.state === "refused"; // the line of the state says it
  let problem = "";
  if (result && !result.ok && !(refused && /_BAD_KEY$/.test(result.code ?? ""))) {
    problem = keyCheckText(result.code, provider);
  } else if (refused) problem = refusedKeyHint(provider);
  let status = problem;
  if (saving) status = strings.keySaving;
  else if (checking) status = strings.keyChecking;

  return (
    <SettingRow label={strings.sttKeyLabel} hint={strings.sttKeyConsole(provider)} htmlFor={inputId}>
      <p className={`key-state ${state.state}`} aria-live="polite">
        <KeyDot state={state.state} />
        {keyStateText(state, today)}
      </p>
      <div role="status" className={!busy && problem ? "result error" : "result"}>
        {status}
      </div>
      <KeyInput id={inputId} saved={saved} value={input.value} onChange={input.setValue} />
      <KeyHint saved={saved} />
      <div className="row">
        <WaitButton className="primary" waiting={busy} disabled={input.value.trim() === ""} onClick={() => void save()}>
          {strings.sttKeySave}
        </WaitButton>
        <WaitButton waiting={busy} disabled={!saved} onClick={check}>
          {strings.sttKeyCheck}
        </WaitButton>
        <WaitButton className="quiet" waiting={busy} disabled={!saved} onClick={remove}>
          {strings.sttKeyDelete}
        </WaitButton>
      </div>
    </SettingRow>
  );
}
