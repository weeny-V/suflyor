import { useState } from "react";
import type { SttProvider } from "../../lib/ws/protocol";
import { providerNames, strings } from "../../ui/strings";

/** Radio group for the provider. */
export function ProviderPicker({
  value,
  onChange,
}: {
  value: SttProvider;
  onChange: (p: SttProvider) => void;
}) {
  return (
    <div role="radiogroup" aria-label={strings.sttProviderLabel} className="providers">
      {(Object.keys(providerNames) as SttProvider[]).map((p) => (
        <label key={p}>
          <input type="radio" name="stt-provider" checked={value === p} onChange={() => onChange(p)} />
          {providerNames[p]}
        </label>
      ))}
    </div>
  );
}

/** Password field that hands the key to `onSubmit` and forgets it at once. */
export function useKeyInput(): { value: string; setValue: (v: string) => void; take: () => string } {
  const [value, setValue] = useState("");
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

export function KeyInput({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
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
  );
}
