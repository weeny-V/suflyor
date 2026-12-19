import { useCallback, useId, useLayoutEffect, useRef, useState } from "react";
import { useShallow } from "zustand/react/shallow";
import type { Send } from "../../features/engine/request";
import { useEngine } from "../../features/engine/store";
import { Hotkeys } from "../../features/hotkeys/Hotkeys";
import { ProfilesSection } from "../../features/profiles/ProfilesSection";
import { useQuit } from "../../features/quit/useQuit";
import { ClaudeSettings } from "../../features/settings/ClaudeSettings";
import { FirstRun } from "../../features/settings/FirstRun";
import { KeysLine } from "../../features/settings/KeysLine";
import { SttSettings } from "../../features/settings/SttSettings";
import { WizardSteps, type WizardStep } from "../../features/settings/WizardSteps";
import { actionErrorText, strings } from "../../ui/strings";
import { TabList, TabPanels, type Tab } from "../../ui/Tabs";
import { Rail } from "./Rail";
import "./main.css";

/** The first-run wizard while the chosen provider has no key, the sections otherwise. That is
 * decided once, when the engine has told what it has: a key deleted later, or a provider
 * without one, is a matter for the settings. */
export function MainWindow({ send }: { send: Send }) {
  const { loaded, hasKey, hasClaude, actionError, setActionError } = useEngine(
    useShallow((s) => ({
      loaded: s.received.keys && s.received.settings,
      hasKey: s.keys[s.settings.sttProvider],
      hasClaude: s.keys.anthropic,
      actionError: s.actionError,
      setActionError: s.setActionError,
    })),
  );
  // "pinned": the user has submitted a key, and `keys.state` with it must not pull the
  // wizard away before the result of the check and the other steps
  const [wizard, setWizard] = useState<"undecided" | "open" | "pinned" | "closed">("undecided");
  const [step, setStep] = useState<WizardStep>("stt");
  const [section, setSection] = useState("profiles");
  const closeWizard = () => {
    setWizard("closed");
    setSection(hasClaude ? "profiles" : "settings"); // «Настроить» in the overlay is about the key
  };
  if (loaded && wizard === "undecided") {
    if (hasKey) closeWizard();
    else setWizard("open");
  }
  if (wizard === "open" && hasKey) closeWizard();

  const choose = (id: string) => {
    setSection(id);
    setActionError(null); // it was about the other section
  };
  const quit = useQuit();
  const idPrefix = useId();

  // the sections share one scrolling page: each of them, and each step, begins at its top, and
  // so does the section after the wizard (it may be the one that was chosen all along)
  const page = useRef<HTMLDivElement>(null);
  const closed = wizard === "closed";
  const toTop = useCallback(() => {
    if (page.current) page.current.scrollTop = 0;
  }, []);
  useLayoutEffect(toTop, [toTop, section, step, closed]);

  let rail, keys, content;
  if (!loaded) content = <p>{strings.connecting}</p>;
  else if (!closed) {
    rail = <WizardSteps step={step} />;
    content = (
      <FirstRun send={send} step={step} onStep={setStep} onPin={() => setWizard("pinned")} onDone={closeWizard} />
    );
  } else {
    const tabs: Tab[] = [
      { id: "profiles", title: strings.tabProfiles, content: <ProfilesSection send={send} toTop={toTop} /> },
      {
        id: "settings",
        title: strings.tabSettings,
        content: (
          <>
            <h2>{strings.tabSettings}</h2>
            <SttSettings send={send} />
            <ClaudeSettings send={send} />
          </>
        ),
      },
      { id: "hotkeys", title: strings.tabHotkeys, content: <Hotkeys /> },
    ];
    rail = <TabList label={strings.tabsLabel} tabs={tabs} chosen={section} onChoose={choose} idPrefix={idPrefix} />;
    keys = <KeysLine onOpen={() => section !== "settings" && choose("settings")} />;
    content = <TabPanels tabs={tabs} chosen={section} idPrefix={idPrefix} />;
  }

  return (
    <div className="app">
      <Rail keys={keys} quit={quit.button}>
        {rail}
      </Rail>
      <main>
        <div role="alert" className="action-error">
          {actionError ? actionErrorText(actionError) : ""}
        </div>
        <div className="page" ref={page}>
          {content}
        </div>
        {quit.question && <div className="quit-question">{quit.question}</div>}
      </main>
    </div>
  );
}
