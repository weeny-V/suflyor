import type { SttLanguage } from "../../lib/ws/protocol";
import { languageNames, languageOrder, strings } from "../../ui/strings";
import { request, type Send } from "../engine/request";
import { KeyForm, ProviderPicker } from "./KeyField";
import { SettingRow } from "./SettingRow";
import { useWantedSettings } from "./useWantedSettings";
import "./settings.css";

export function SttSettings({ send }: { send: Send }) {
  const { sttProvider, sttLanguages } = useWantedSettings();

  const toggleLanguage = (lang: SttLanguage) => {
    const next = languageOrder.filter((l) => (l === lang ? !sttLanguages.includes(l) : sttLanguages.includes(l)));
    if (next.length === 0) return;
    void request(send, { type: "settings.set", stt_languages: next as [SttLanguage, ...SttLanguage[]] });
  };

  return (
    <section className="section">
      <h3>{strings.sttTitle}</h3>
      <SettingRow label={strings.sttProviderLabel}>
        <ProviderPicker
          value={sttProvider}
          onChange={(p) => void request(send, { type: "settings.set", stt_provider: p })}
        />
      </SettingRow>
      <SettingRow label={strings.sttLanguagesLabel}>
        <div role="group" aria-label={strings.sttLanguagesLabel} className="languages">
          {languageOrder.map((lang) => {
            const checked = sttLanguages.includes(lang);
            return (
              <label key={lang}>
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={checked && sttLanguages.length === 1}
                  onChange={() => toggleLanguage(lang)}
                />
                {languageNames[lang]}
              </label>
            );
          })}
        </div>
        <p className="hint">{strings.sttLanguagesHint}</p>
      </SettingRow>
      <KeyForm provider={sttProvider} send={send} />
    </section>
  );
}
