import type { Command } from "../../lib/ws/protocol";
import { LevelBars } from "../../ui/LevelBars";
import { strings } from "../../ui/strings";
import { useEngine } from "../engine/store";
import { RecordButton } from "./RecordButton";

/** The top of the overlay; the window is dragged by it. Tauri looks only at the element under the
 * pointer, so every part that is not a button is a drag region too; the level bars let the
 * pointer through to the strip (overlay.css). */
export function Strip({
  listening,
  linked,
  label,
  act,
}: {
  listening: boolean;
  /** The engine is connected and recognition is not reconnecting. */
  linked: boolean;
  label: string;
  act: (cmd: Command) => void;
}) {
  const db = useEngine((s) => s.audio.db);
  const connected = useEngine((s) => s.conn === "open");
  const state = listening ? strings.stateListening : strings.stateIdle;
  return (
    <div className="strip" data-tauri-drag-region>
      <LevelBars db={db} />
      <span className="state" data-tauri-drag-region>
        {linked ? state : strings.stateNoLink}
      </span>
      {listening && (
        <>
          <RecordButton label={label} act={act} />
          <button type="button" className="stop" disabled={!connected} onClick={() => act({ type: "audio.stop" })}>
            {strings.stop}
          </button>
        </>
      )}
    </div>
  );
}
