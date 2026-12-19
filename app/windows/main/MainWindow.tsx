import { useEffect, useRef, useState } from "react";
import { useShallow } from "zustand/react/shallow";
import { isSaving } from "../../features/engine/pending";
import type { Send } from "../../features/engine/request";
import { useEngine } from "../../features/engine/store";
import { useUnsaved } from "../../features/profiles/editing";
import { ProfilesSection } from "../../features/profiles/ProfilesSection";
import { isUploading, useUploads } from "../../features/profiles/uploads";
import { ClaudeSettings } from "../../features/settings/ClaudeSettings";
import { FirstRun } from "../../features/settings/FirstRun";
import { KeysLine } from "../../features/settings/KeysLine";
import { SttSettings } from "../../features/settings/SttSettings";
import { quitApp } from "../../lib/tauri/engine";
import { Confirm } from "../../ui/Confirm";
import { actionErrorText, strings } from "../../ui/strings";
import { Tabs } from "../../ui/Tabs";
import { WaitButton } from "../../ui/WaitButton";
import "./main.css";

function Hotkeys() {
  return (
    <section className="section">
      <h2>{strings.hotkeysTitle}</h2>
      <table>
        <tbody>
          {strings.hotkeys.map(([keys, action]) => (
            <tr key={keys}>
              <td>
                <kbd>{keys}</kbd>
              </td>
              <td>{action}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>{strings.hotkeysOnlyRunning}</p>
      <p>{strings.relaunchHint}</p>
    </section>
  );
}

const quitQuestions = {
  unsaved: { question: strings.unsavedAsk, yes: strings.unsavedLeave },
  uploading: { question: strings.uploadingQuitAsk, yes: strings.uploadingQuit },
  both: { question: strings.unsavedAndUploadingAsk, yes: strings.uploadingQuit },
  saving: { question: strings.savingQuitAsk, yes: strings.uploadingQuit },
};

/** How long quitting waits for what is being saved before it asks. */
const QUIT_WAIT_MS = 3000;

/** «Выйти из Суфлёра»; asks first if something typed or some file would be lost. The engine
 * has only a moment to finish when it is stopped, so a save on its way is waited for. */
function Quit() {
  const unsaved = useUnsaved();
  const uploading = useUploads((s) => isUploading(s.items));
  const { saving, failed } = useEngine(
    useShallow((s) => ({ saving: s.pending.some(isSaving), failed: s.actionError !== null })),
  );
  const [step, setStep] = useState<"waiting" | keyof typeof quitQuestions | null>(null);
  const [gaveUp, setGaveUp] = useState(false); // the user does not need the unsaved text
  const button = useRef<HTMLButtonElement>(null);

  const next = (textIsLost: boolean): typeof step => {
    // the engine takes a save only after the files that were sent before it
    if (uploading) return textIsLost || saving ? "both" : "uploading";
    if (textIsLost) return "unsaved";
    return saving ? "waiting" : null;
  };
  const start = () => {
    const first = next(unsaved);
    setGaveUp(false);
    setStep(first);
    if (first === null) void quitApp();
  };
  const confirm = () => {
    if (step === "unsaved" && saving) {
      setGaveUp(true);
      setStep("waiting");
      button.current?.focus();
    } else void quitApp();
  };

  const waiting = step === "waiting" && saving;
  const saved = step === "waiting" && !saving;
  const question = saved ? next(failed || (unsaved && !gaveUp)) : null;
  if (question) setStep(question);
  useEffect(() => {
    if (saved) void quitApp(); // with a question the step is another one by now
  }, [saved]);
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(() => setStep("saving"), QUIT_WAIT_MS);
    return () => clearTimeout(timer);
  }, [waiting]);

  return (
    <footer>
      {step !== null && step !== "waiting" && (
        <Confirm
          key={step}
          {...quitQuestions[step]}
          no={strings.unsavedStay}
          onConfirm={confirm}
          onCancel={() => setStep(null)}
        />
      )}
      <div className="quit">
        <WaitButton ref={button} aria-describedby="quit-hint" waiting={waiting} onClick={start}>
          {waiting ? strings.savingAndQuitting : strings.quit}
        </WaitButton>
        <p id="quit-hint">{strings.quitHint}</p>
      </div>
    </footer>
  );
}

function MainTabs({ send }: { send: Send }) {
  const { hasClaude, setActionError } = useEngine(
    useShallow((s) => ({ hasClaude: s.keys.anthropic, setActionError: s.setActionError })),
  );
  // «Настроить» in the overlay is about the key
  const [chosen, setChosen] = useState(hasClaude ? "profiles" : "settings");
  const choose = (id: string) => {
    setChosen(id);
    setActionError(null); // it was about the other tab
  };
  return (
    <>
      <KeysLine onOpen={() => chosen !== "settings" && choose("settings")} />
      <Tabs
        label={strings.tabsLabel}
        chosen={chosen}
        onChoose={choose}
        tabs={[
          {
            id: "profiles",
            title: strings.tabProfiles,
            content: <ProfilesSection send={send} />,
          },
          {
            id: "settings",
            title: strings.tabSettings,
            content: (
              <>
                <SttSettings send={send} />
                <ClaudeSettings send={send} />
              </>
            ),
          },
          { id: "hotkeys", title: strings.tabHotkeys, content: <Hotkeys /> },
        ]}
      />
    </>
  );
}

/** The first-run wizard while the chosen provider has no key, the tabs otherwise. That is
 * decided once, when the engine has told what it has: a key deleted later, or a provider
 * without one, is a matter for the settings. */
export function MainWindow({ send }: { send: Send }) {
  const { loaded, hasKey, actionError } = useEngine(
    useShallow((s) => ({
      loaded: s.received.keys && s.received.settings,
      hasKey: s.keys[s.settings.sttProvider],
      actionError: s.actionError,
    })),
  );
  // "pinned": the user has submitted a key, and `keys.state` with it must not pull the
  // wizard away before the result of the check and the other steps
  const [wizard, setWizard] = useState<"undecided" | "open" | "pinned" | "closed">("undecided");
  if (loaded && wizard === "undecided") setWizard(hasKey ? "closed" : "open");
  if (wizard === "open" && hasKey) setWizard("closed");

  let content;
  if (!loaded) content = <p>{strings.connecting}</p>;
  else if (wizard !== "closed") {
    content = <FirstRun send={send} onPin={() => setWizard("pinned")} onDone={() => setWizard("closed")} />;
  } else {
    content = <MainTabs send={send} />;
  }

  return (
    <main>
      <h1>{strings.mainTitle}</h1>
      <div role="alert" className="action-error">
        {actionError ? actionErrorText(actionError) : ""}
      </div>
      {content}
      <Quit />
    </main>
  );
}
