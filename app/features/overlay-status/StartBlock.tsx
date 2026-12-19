import type { Command } from "../../lib/ws/protocol";
import { strings } from "../../ui/strings";
import { useEngine } from "../engine/store";
import { RecordButton } from "./RecordButton";

/** What is needed before listening and only then. `compact`: there are answers under it, they need
 * the height more. The text of the label lives in the overlay: it outlives this block. */
export function StartBlock({
  compact,
  label,
  onLabel,
  act,
}: {
  compact: boolean;
  label: string;
  onLabel: (label: string) => void;
  act: (cmd: Command) => void;
}) {
  const device = useEngine((s) => s.audio.device);
  const recording = useEngine((s) => s.record.recording);
  const connected = useEngine((s) => s.conn === "open");
  return (
    <div className={compact ? "start compact" : "start"}>
      <div className="device">{device ?? strings.noDevice}</div>
      <button type="button" className="primary" disabled={!connected} onClick={() => act({ type: "audio.start" })}>
        {strings.listen}
      </button>
      <RecordButton label={label} act={act} />
      <input
        className="label"
        type="text"
        value={label}
        maxLength={40}
        autoComplete="off"
        spellCheck={false}
        placeholder={strings.recordLabelPlaceholder}
        aria-label={strings.recordLabel}
        disabled={!connected || recording}
        onChange={(e) => onLabel(e.target.value)}
      />
    </div>
  );
}
