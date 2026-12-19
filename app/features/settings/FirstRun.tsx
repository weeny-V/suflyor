import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useShallow } from "zustand/react/shallow";
import type { KeyProvider } from "../../lib/ws/protocol";
import { Field } from "../../ui/Field";
import { keyCheckText, strings } from "../../ui/strings";
import { WaitButton } from "../../ui/WaitButton";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";
import { ProfileEditor } from "../profiles/ProfileEditor";
import { KeyHint, KeyInput, ProviderPicker, useKey, useKeyInput } from "./KeyField";
import { SoundStep } from "./SoundStep";
import { StepTitle } from "./StepTitle";
import { useWantedSettings } from "./useWantedSettings";
import type { WizardStep } from "./WizardSteps";
import "./settings.css";

type KeyStepProps = {
  provider: KeyProvider;
  send: Send;
  title: ReactNode;
  onSubmit?: () => void;
  onWorks: () => void;
  onSkip?: () => void;
  children: ReactNode;
};

/** A step that asks for a key and goes on when the key works. */
function KeyStep({ provider, send, title, onSubmit, onWorks, onSkip, children }: KeyStepProps) {
  const { saved, saving, checking, result } = useKey(provider);
  const clearKeyCheck = useEngine((s) => s.clearKeyCheck);
  // then the check was made with the old key
  const notSaved = useEngine((s) => typeof s.actionError === "object" && s.actionError?.code === "KEY_SAVE_FAILED");
  const input = useKeyInput(provider);
  const inputId = useId();
  const [submitted, setSubmitted] = useState(false);
  const answered = submitted && !checking && !notSaved && result !== null;
  const works = answered && result.ok;
  const failed = answered && !result.ok;
  // no network, no money or no answer: that says nothing about the key itself
  const refused = /_(BAD|NO)_KEY$/.test(result?.code ?? "");
  const unchecked = submitted && saved && !saving && !checking && !works && !refused;

  // only a result that answers a check made in this step moves on
  useEffect(() => {
    if (works) onWorks();
    // oxlint-disable-next-line react/exhaustive-deps -- deliberate: once per answer, not per new callback
  }, [works]);

  // in a low window its place is below the edge, under the button just pressed
  const status = checking ? strings.keyChecking : failed ? keyCheckText(result.code, provider) : "";
  const statusLine = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (status) statusLine.current?.scrollIntoView({ block: "nearest" });
  }, [status]);

  const check = () => {
    onSubmit?.();
    clearKeyCheck();
    setSubmitted(true);
    // an empty (or blank) field with a key already saved is a retry: only the check goes
    // out; a blank key would make the engine delete the saved one
    if (input.value.trim() !== "") void request(send, { type: "keys.set", provider, key: input.take() });
    void request(send, { type: "keys.check", provider });
  };

  const remove = () => {
    clearKeyCheck();
    void request(send, { type: "keys.set", provider, key: "" });
  };

  return (
    <section>
      {title}
      <div className="form">
        {children}
        <Field label={strings.sttKeyLabel} htmlFor={inputId}>
          <KeyInput id={inputId} saved={saved} value={input.value} onChange={input.setValue} />
          <p className="hint">{strings.sttKeyConsole(provider)}</p>
          <KeyHint saved={saved} />
        </Field>
        <div className="row">
          <WaitButton
            className="primary"
            waiting={saving || checking}
            disabled={input.value.trim() === "" && !saved && !checking}
            onClick={check}
          >
            {strings.wizardCheck}
          </WaitButton>
          {failed && saved && (
            <button type="button" onClick={remove}>
              {strings.sttKeyDelete}
            </button>
          )}
          {unchecked && !onSkip && (
            <button type="button" onClick={onWorks}>
              {strings.wizardKeepKey}
            </button>
          )}
          {onSkip && (
            <button type="button" onClick={onSkip}>
              {strings.wizardSkip}
            </button>
          )}
        </div>
        <div role="status" ref={statusLine} className={failed ? "result error" : "result"}>
          {status}
        </div>
      </div>
    </section>
  );
}

type Props = {
  send: Send;
  /** Kept by the window: it shows the steps beside the page. */
  step: WizardStep;
  onStep: (step: WizardStep) => void;
  onDone: () => void;
  /** Called when the user submits a key: from then on the wizard must outlive `keys.state`. */
  onPin?: () => void;
};

/** Recognition, sound, the Claude key, the first profile. The last two can be skipped, and
 * are not asked for if they are there already. */
export function FirstRun({ send, step, onStep, onDone, onPin }: Props) {
  const { hasClaude, hasProfile } = useEngine(
    useShallow((s) => ({ hasClaude: s.keys.anthropic, hasProfile: s.profiles.items.length > 0 })),
  );
  const { sttProvider } = useWantedSettings();

  const afterClaude = () => (hasProfile ? onDone() : onStep("profile"));
  const afterSound = () => (hasClaude ? afterClaude() : onStep("claude"));

  switch (step) {
    case "stt":
      return (
        <KeyStep
          provider={sttProvider}
          send={send}
          title={<StepTitle>{strings.wizardTitle}</StepTitle>}
          onSubmit={onPin}
          onWorks={() => onStep("sound")}
        >
          <Field label={strings.sttProviderLabel}>
            <ProviderPicker
              value={sttProvider}
              onChange={(p) => void request(send, { type: "settings.set", stt_provider: p })}
            />
          </Field>
        </KeyStep>
      );
    case "sound":
      return <SoundStep send={send} last={hasClaude && hasProfile} onNext={afterSound} />;
    case "claude":
      return (
        <KeyStep
          key="claude"
          provider="anthropic"
          send={send}
          title={<StepTitle focus>{strings.wizardClaude}</StepTitle>}
          onWorks={afterClaude}
          onSkip={afterClaude}
        >
          <p className="hint">{strings.wizardClaudeHint}</p>
        </KeyStep>
      );
    case "profile":
      return (
        <ProfileEditor
          wizard
          send={send}
          profileId={null}
          title={<StepTitle focus>{strings.wizardProfile}</StepTitle>}
          onLeave={onDone}
        />
      );
  }
}
