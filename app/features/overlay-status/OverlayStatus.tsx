import { useEffect, useMemo, useState } from "react";
import { openMainWindow } from "../../lib/tauri/engine";
import type { Command } from "../../lib/ws/protocol";
import { LevelMeter } from "../../ui/LevelMeter";
import { errorText, strings } from "../../ui/strings";
import { useEngine } from "../engine/store";
import { TranscriptLine } from "../transcript/TranscriptLine";
import "./overlay.css";

function baseName(path: string): string {
  return path.split(/[\\/]/).pop() ?? path;
}

/** Whole seconds left until `target` (ms since epoch), read from the clock at render time and
 * never below 0. The interval only forces a re-render each second while `active`. */
function useCountdown(active: boolean, target: number): number {
  const [, setTick] = useState(0);
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => setTick((t) => t + 1), 1000);
    return () => clearInterval(id);
  }, [active, target]);
  return Math.max(0, Math.ceil((target - Date.now()) / 1000));
}

export function OverlayStatus({ send }: { send: (cmd: Command) => boolean }) {
  const { conn, engine, audio, record, error, notice, stt, transcript, settings, clearNotice } = useEngine();
  const them = stt.them;
  const reconnecting = them.state === "reconnecting";
  // the target is fixed when the event arrives: a new stt.state object restarts the countdown
  const retryTarget = useMemo(() => Date.now() + (them.retryIn ?? 0) * 1000, [them]);
  const retryLeft = useCountdown(reconnecting, retryTarget);
  const [label, setLabel] = useState("");
  const connected = conn === "open";

  let status = "";
  let isError = false;
  if (engine === "restarting") status = strings.engineRestarting;
  else if (!connected) status = strings.connecting;
  else if (reconnecting && (!error || error.code.startsWith("STT_"))) {
    status =
      error?.code === "STT_RATE_LIMIT"
        ? errorText.STT_RATE_LIMIT() + strings.sttRetrySuffix(retryLeft)
        : strings.sttReconnecting(retryLeft);
    isError = true;
  } else if (error) {
    status = errorText[error.code]({ provider: settings.sttProvider, ...error.details });
    isError = true;
  } else if (notice) status = strings[notice];
  else if (record.lastSaved) status = strings.saved(baseName(record.lastSaved));

  const needsSetup = connected && (error?.code === "STT_NO_KEY" || error?.code === "STT_BAD_KEY");

  // any user action dismisses the after-restart notice
  const act = (cmd: Command) => {
    clearNotice();
    send(cmd);
  };

  const toggleRecord = () => {
    if (record.recording) return act({ type: "record.stop" });
    const trimmed = label.trim();
    act(trimmed ? { type: "record.start", label: trimmed } : { type: "record.start" });
  };

  return (
    <div className="overlay">
      <div className="drag" data-tauri-drag-region />
      <div className="device" title={audio.device ?? undefined}>
        {audio.device ?? strings.noDevice}
      </div>
      <TranscriptLine finals={transcript.them.finals} partial={transcript.them.partial} />
      <LevelMeter db={audio.db} />
      <div className="buttons">
        <button
          type="button"
          disabled={!connected}
          onClick={() => act({ type: audio.running ? "audio.stop" : "audio.start" })}
        >
          {audio.running ? strings.stop : strings.listen}
        </button>
        <button type="button" disabled={!connected} onClick={toggleRecord}>
          {record.recording ? strings.recordStop(record.seconds) : strings.record}
        </button>
        <input
          className="label"
          type="text"
          value={label}
          maxLength={40}
          placeholder={strings.recordLabelPlaceholder}
          aria-label={strings.recordLabel}
          disabled={!connected || record.recording}
          onChange={(e) => setLabel(e.target.value)}
        />
      </div>
      <div className={isError ? "status error" : "status"} role="status">
        {status}
      </div>
      {needsSetup && (
        <button type="button" onClick={() => void openMainWindow()}>
          {strings.configure}
        </button>
      )}
    </div>
  );
}
