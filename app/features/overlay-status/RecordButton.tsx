import type { Command } from "../../lib/ws/protocol";
import { strings } from "../../ui/strings";
import { useEngine } from "../engine/store";

/** Stands in the strip while listening and in the start block before it. The recording gets
 * `label`, unless it is blank. */
export function RecordButton({ label, act }: { label: string; act: (cmd: Command) => void }) {
  const { recording, seconds } = useEngine((s) => s.record);
  const connected = useEngine((s) => s.conn === "open");
  const toggle = () => {
    if (recording) return act({ type: "record.stop" });
    const trimmed = label.trim();
    act(trimmed ? { type: "record.start", label: trimmed } : { type: "record.start" });
  };
  return (
    <button type="button" className={recording ? "record live" : "record"} disabled={!connected} onClick={toggle}>
      <i className="mark" />
      {recording ? strings.recordStop(seconds) : strings.record}
    </button>
  );
}
