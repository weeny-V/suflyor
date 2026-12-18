import type { Command, SttLanguage } from "../../lib/ws/protocol";
import { keyCheckText, languageNames, languageOrder, strings } from "../../ui/strings";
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

  const languages = settings.sttLanguages;
  const toggleLanguage = (lang: SttLanguage) => {
    const next = languageOrder.filter((l) => (l === lang ? !languages.includes(l) : languages.includes(l)));
    if (next.length === 0) return;
    send({ type: "settings.set", stt_languages: next as [SttLanguage, ...SttLanguage[]] });
  };

  return (
    <section className="stt">
      <h2>{strings.sttTitle}</h2>
      <ProviderPicker value={provider} onChange={(p) => send({ type: "settings.set", stt_provider: p })} />
      <fieldset className="languages">
        <legend>{strings.sttLanguagesLabel}</legend>
        {languageOrder.map((lang) => {
          const checked = languages.includes(lang);
          return (
            <label key={lang}>
              <input
                type="checkbox"
                checked={checked}
                disabled={checked && languages.length === 1}
                onChange={() => toggleLanguage(lang)}
              />
              {languageNames[lang]}
            </label>
          );
        })}
      </fieldset>
      <p className="hint">{strings.sttLanguagesHint}</p>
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
        {result ? (result.ok ? strings.sttKeyWorks : keyCheckText(result.code, provider)) : ""}
      </div>
    </section>
  );
}
