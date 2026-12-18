import { create } from "zustand";
import type { ConnState } from "../../lib/ws/client";
import type { ErrorCode, Event } from "../../lib/ws/protocol";

export type EngineStatus = "starting" | "ready" | "restarting";
/** One-line hint after an engine restart cut off what the user was doing. */
export type Notice = "recordingInterrupted" | "listeningInterrupted";

export type EngineView = {
  conn: ConnState;
  engine: EngineStatus;
  audio: { running: boolean; device: string | null; db: number };
  record: { recording: boolean; seconds: number; lastSaved: string | null };
  error: { code: ErrorCode; details?: { device?: string; seconds?: number } } | null;
  notice: Notice | null;
};

export const SILENCE_CLEAR_DB = -50;
const FLOOR_DB = -120;

export const initialView: EngineView = {
  conn: "connecting",
  engine: "starting",
  audio: { running: false, device: null, db: FLOOR_DB },
  record: { recording: false, seconds: 0, lastSaved: null },
  error: null,
  notice: null,
};

function clearIf(error: EngineView["error"], code: ErrorCode): EngineView["error"] {
  return error?.code === code ? null : error;
}

export function reduce(s: EngineView, e: Event): EngineView {
  switch (e.type) {
    case "engine.ready":
      // a (possibly new) engine: its own audio.state / record.state snapshots follow,
      // and they clear the notice again if the same engine is still running
      return {
        ...s,
        engine: "ready",
        record: { recording: false, seconds: 0, lastSaved: s.record.lastSaved },
        error: clearIf(s.error, "AUDIO_SILENCE"),
        notice: s.record.recording ? "recordingInterrupted" : s.audio.running ? "listeningInterrupted" : s.notice,
      };
    case "audio.state":
      return {
        ...s,
        audio: { running: e.running, device: e.device, db: e.running ? s.audio.db : FLOOR_DB },
        error: clearIf(s.error, e.running ? "AUDIO_NO_DEVICE" : "AUDIO_SILENCE"),
        notice: e.running ? null : s.notice,
      };
    case "audio.level":
      return {
        ...s,
        audio: { ...s.audio, db: e.db },
        error: s.error?.code === "AUDIO_SILENCE" && e.db > SILENCE_CLEAR_DB ? null : s.error,
      };
    case "record.state":
      return {
        ...s,
        record: {
          recording: e.recording,
          seconds: e.seconds,
          lastSaved: e.recording ? null : s.record.lastSaved,
        },
        error: e.recording && s.error?.code === "RECORD_FAILED" ? null : s.error,
        notice: e.recording ? null : s.notice,
      };
    case "record.saved":
      return { ...s, record: { recording: false, seconds: 0, lastSaved: e.path } };
    case "error":
      return { ...s, error: e.details ? { code: e.code, details: e.details } : { code: e.code } };
    case "pong":
    // stage 2 events: the UI consumes them in later tasks
    case "transcript.partial":
    case "transcript.final":
    case "transcript.history":
    case "stt.state":
    case "keys.state":
    case "keys.checked":
    case "settings.state":
      return s;
  }
}

type Actions = {
  apply: (e: Event) => void;
  setConn: (c: ConnState) => void;
  setEngine: (s: EngineStatus) => void;
  clearNotice: () => void;
};

export const useEngine = create<EngineView & Actions>()((set) => ({
  ...initialView,
  apply: (e) => set((s) => reduce(s, e)),
  setConn: (conn) => set({ conn }),
  setEngine: (engine) => set({ engine }),
  clearNotice: () => set({ notice: null }),
}));
