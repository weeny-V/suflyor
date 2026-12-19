import { useState } from "react";
import { useShallow } from "zustand/react/shallow";
import type { Send } from "../../features/engine/request";
import { useEngine } from "../../features/engine/store";
import { useUnsaved } from "../../features/profiles/editing";
import { ProfilesSection } from "../../features/profiles/ProfilesSection";
import { isUploading, useUploads } from "../../features/profiles/uploads";
import { ClaudeSettings } from "../../features/settings/ClaudeSettings";
import { FirstRun } from "../../features/settings/FirstRun";
import { SttSettings } from "../../features/settings/SttSettings";
import { quitApp } from "../../lib/tauri/engine";
import { Confirm } from "../../ui/Confirm";
import { actionErrorText, strings } from "../../ui/strings";
import { Tabs } from "../../ui/Tabs";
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
      <p>{strings.relaunchHint}</p>
    </section>
  );
}

/** «Выйти из Суфлёра»; asks first if something typed or some file would be lost. */
function Quit() {
  const unsaved = useUnsaved();
  const uploading = useUploads((s) => isUploading(s.items));
  const [asking, setAsking] = useState<"unsaved" | "uploading" | null>(null);
  const askOrQuit = () => {
    if (unsaved) setAsking("unsaved");
    else if (uploading) setAsking("uploading");
    else void quitApp();
  };
  return (
    <footer>
      {asking && (
        <Confirm
          question={asking === "unsaved" ? strings.unsavedAsk : strings.uploadingQuitAsk}
          yes={asking === "unsaved" ? strings.unsavedLeave : strings.uploadingQuit}
          no={strings.unsavedStay}
          onConfirm={() => void quitApp()}
          onCancel={() => setAsking(null)}
        />
      )}
      <button type="button" onClick={askOrQuit}>
        {strings.quit}
      </button>
    </footer>
  );
}

/** The first-run wizard while the chosen provider has no key, the tabs otherwise. That is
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
  if (loaded && wizard === "undecided") setWizard(hasKey ? "closed" : "open");
  if (wizard === "open" && hasKey) setWizard("closed");

  let content;
  if (!loaded) content = <p>{strings.connecting}</p>;
  else if (wizard !== "closed") {
    content = <FirstRun send={send} onPin={() => setWizard("pinned")} onDone={() => setWizard("closed")} />;
  } else {
    content = (
      <Tabs
        label={strings.tabsLabel}
        initial={hasClaude ? "profiles" : "settings"} // «Настроить» in the overlay is about the key
        onChange={() => setActionError(null)}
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
    );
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
