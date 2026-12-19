import { useCallback, useEffect, useMemo, useState } from "react";
import { useShallow } from "zustand/react/shallow";
import { openMainWindow } from "../../lib/tauri/engine";
import type { Command, ErrorCode } from "../../lib/ws/protocol";
import { LevelMeter } from "../../ui/LevelMeter";
import { errorText, strings } from "../../ui/strings";
import { AnswerList } from "../answers/AnswerList";
import { SkipNote } from "../answers/SkipNote";
import { isListening, useEngine, type EngineError } from "../engine/store";
import { TranscriptLine } from "../transcript/TranscriptLine";
import { useCapture, useHotkeys, useOverlaySize } from "./useShell";
import "./overlay.css";

const SETUP_CODES: ErrorCode[] = ["STT_NO_KEY", "STT_BAD_KEY", "LLM_NO_KEY", "LLM_BAD_KEY"];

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
  // oxlint-disable-next-line react/purity -- deliberate: the clock is read at render time, the interval only re-renders
  return Math.max(0, Math.ceil((target - Date.now()) / 1000));
}

export function OverlayStatus({ send }: { send: (cmd: Command) => boolean }) {
  // not the answers: they change with every piece of text, and AnswerList follows them by itself
  const {
    conn,
    engine,
    audio,
    record,
    error,
    notice,
    stt,
    sttError,
    transcript,
    settings,
    skipped,
    onlyMe,
    answersState,
  } = useEngine(
    useShallow((s) => ({
      conn: s.conn,
      engine: s.engine,
      audio: s.audio,
      record: s.record,
      error: s.error,
      notice: s.notice,
      stt: s.stt,
      sttError: s.sttError,
      transcript: s.transcript,
      settings: s.settings,
      skipped: s.skipped,
      onlyMe: s.profiles.items.some((p) => p.id === s.profiles.activeId && p.mode === "only_me"),
      answersState: s.answersState,
    })),
  );
  const them = stt.them;
  const sttProblem = sttError.them;
  const reconnecting = them.state === "reconnecting";
  const sttDown = them.state === "off" || them.state === "stopped";
  const listening = isListening({ answersState, stt });
  // the target is fixed when the event arrives: a new stt.state object restarts the countdown
  // oxlint-disable-next-line react/purity -- deliberate: the target time is fixed once per event
  const retryTarget = useMemo(() => Date.now() + (them.retryIn ?? 0) * 1000, [them]);
  const retryLeft = useCountdown(reconnecting, retryTarget);
  const [label, setLabel] = useState("");
  const connected = conn === "open";

  const describe = (e: EngineError) => errorText[e.code]({ provider: settings.sttProvider, ...e.details });

  // priority: the engine link, why recognition is down, the reconnect countdown, sound, why there
  // are no answers, then what is over but stays here until the next such event (a failed recording)
  let status = "";
  let isError = false;
  let problem: EngineError | null = null;
  if (engine === "restarting") status = strings.engineRestarting;
  else if (!connected) status = strings.connecting;
  else if (sttProblem && sttDown) problem = sttProblem;
  else if (reconnecting) {
    status =
      sttProblem?.code === "STT_RATE_LIMIT"
        ? errorText.STT_RATE_LIMIT() + strings.sttRetrySuffix(retryLeft)
        : strings.sttReconnecting(retryLeft);
    isError = true;
  } else if (error?.code.startsWith("AUDIO_")) problem = error;
  else if (sttProblem) problem = sttProblem;
  else if (answersState.state === "blocked") problem = { code: answersState.code ?? "LLM_FAILED" };
  else if (error) problem = error;
  else if (notice) status = strings[notice];
  else if (record.lastSaved) status = strings.saved(baseName(record.lastSaved));
  if (problem) {
    status = describe(problem);
    isError = true;
  }

  const needsSetup = problem !== null && SETUP_CODES.includes(problem.code);

  // any user action dismisses the after-restart notice
  const act = useCallback(
    (cmd: Command) => {
      useEngine.getState().clearNotice();
      send(cmd);
    },
    [send],
  );
  useHotkeys(act);
  useCapture(act);
  useOverlaySize();

  const toggleRecord = () => {
    if (record.recording) return act({ type: "record.stop" });
    const trimmed = label.trim();
    act(trimmed ? { type: "record.start", label: trimmed } : { type: "record.start" });
  };

  return (
    <div className="overlay">
      <div className="drag" data-tauri-drag-region />
      <div className="device">{audio.device ?? strings.noDevice}</div>
      <LevelMeter db={audio.db} />
      <div className="buttons">
        <button
          type="button"
          disabled={!connected}
          onClick={() => act({ type: listening ? "audio.stop" : "audio.start" })}
        >
          {listening ? strings.stop : strings.listen}
        </button>
        <button type="button" disabled={!connected} onClick={toggleRecord}>
          {record.recording ? strings.recordStop(record.seconds) : strings.record}
        </button>
        <input
          className="label"
          type="text"
          value={label}
          maxLength={40}
          autoComplete="off"
          spellCheck={false}
          placeholder={strings.recordLabelPlaceholder}
          aria-label={strings.recordLabel}
          disabled={!connected || record.recording}
          onChange={(e) => setLabel(e.target.value)}
        />
      </div>
      <div className="heard">
        <TranscriptLine finals={transcript.them.finals} partial={transcript.them.partial} />
        <SkipNote skipped={skipped} onlyMe={onlyMe} />
      </div>
      <AnswerList />
      <div className={isError ? "status error" : "status"} role="status">
        {status}
      </div>
      {needsSetup && (
        <button type="button" className="configure" onClick={() => void openMainWindow()}>
          {strings.configure}
        </button>
      )}
    </div>
  );
}
