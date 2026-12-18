import { useState } from "react";
import type { Command } from "../../lib/ws/protocol";
import { LevelMeter } from "../../ui/LevelMeter";
import { errorText, strings } from "../../ui/strings";
import { useEngine } from "../engine/store";
import "./overlay.css";

function baseName(path: string): string {
  return path.split(/[\\/]/).pop() ?? path;
}

export function OverlayStatus({ send }: { send: (cmd: Command) => boolean }) {
  const { conn, engine, audio, record, error, notice, clearNotice } = useEngine();
  const [label, setLabel] = useState("");
  const connected = conn === "open";

  let status = "";
  let isError = false;
  if (engine === "restarting") status = strings.engineRestarting;
  else if (!connected) status = strings.connecting;
  else if (error) {
    status = errorText[error.code](error.details);
    isError = true;
  } else if (notice) status = strings[notice];
  else if (record.lastSaved) status = strings.saved(baseName(record.lastSaved));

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
    </div>
  );
}
