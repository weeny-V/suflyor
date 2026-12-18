import { useState } from "react";
import type { Command } from "../../lib/ws/protocol";
import { strings } from "../../ui/strings";
import { useEngine } from "../engine/store";
import { FirstRun } from "./FirstRun";
import { SttSettings } from "./SttSettings";

/** First-run wizard while the chosen provider has no key, the settings section otherwise. */
export function SttSection({ send }: { send: (cmd: Command) => boolean }) {
  const { received, keys, settings } = useEngine();
  // set once the user submits a key in the wizard, so `keys.state` with the key
  // does not pull the wizard away before the check result and step 2
  const [pinned, setPinned] = useState(false);

  if (!received.keys || !received.settings) return <p>{strings.connecting}</p>;
  if (pinned || !keys[settings.sttProvider]) {
    return (
      <FirstRun
        send={send}
        onPin={() => setPinned(true)}
        onDone={() => setPinned(false)}
      />
    );
  }
  return <SttSettings send={send} />;
}
